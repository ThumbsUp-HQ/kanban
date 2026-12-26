// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import React, { useState, useContext, useMemo, useRef, useEffect, type JSX } from 'react';
import { Callout } from '../../components/ui/Callout';
import { AdvancedSection } from '../../ui/AdvancedSection';
import {
  useQuery,
  useMutation,
  useQueryClient,
  QueryClientContext,
  QueryClientProvider,
  QueryClient,
} from '@tanstack/react-query';
import {
  fetchUserPreferences,
  updateUserPreferences,
  type AgentOnboardingPrefs,
  type ExecutionTopology,
  type OnboardingLevel,
  type PersistenceScope,
  type PlanningSubagentsMode,
} from './personalSettingsApi';
import {
  LEVEL_DEFAULTS,
  ONBOARDING_LEVEL_META,
  buildAgentOnboardingPrompt,
  buildCastQueryString,
  countLevelOverrides,
  resolveEffectiveCastConfig,
} from './agentOnboardingPrompt';
import { StudioDocLink } from '../../components/help/StudioDocLink';
import { FieldHelpHint } from '../../components/help/FieldHelpHint';
import { copyToClipboard } from '../../utils/clipboard';
import './AgentOnboardingPromptCard.css';

export interface AgentOnboardingConfigSnapshot {
  prefs: AgentOnboardingPrefs;
  prompt: string;
  llmsUrl: string;
}

export interface AgentOnboardingPromptCardProps {
  projectKey?: string | undefined;
  initialLevel?: OnboardingLevel | undefined;
  onConfigChange?: ((snapshot: AgentOnboardingConfigSnapshot) => void) | undefined;
  hideSaveButton?: boolean | undefined;
  compact?: boolean | undefined;
}

const PLANNING_OPTIONS: readonly { value: PlanningSubagentsMode; label: string }[] = [
  { value: 'none', label: 'Off' },
  { value: 'single', label: 'Lean' },
  { value: 'multi', label: 'Full' },
];

function AgentOnboardingPromptCardInner({
  projectKey,
  initialLevel,
  onConfigChange,
  hideSaveButton = false,
  compact = false,
}: AgentOnboardingPromptCardProps): JSX.Element {
  const queryClient = useQueryClient();

  const { data: prefData, isLoading } = useQuery({
    queryKey: ['userPreferences'],
    queryFn: fetchUserPreferences,
  });

  const [levelInput, setLevelInput] = useState<OnboardingLevel | null>(initialLevel ?? null);
  const [installTicketSkillInput, setInstallTicketSkillInput] = useState<boolean | null>(null);
  const [installManagerSkillInput, setInstallManagerSkillInput] = useState<boolean | null>(null);
  const [planningSubagentsInput, setPlanningSubagentsInput] =
    useState<PlanningSubagentsMode | null>(null);
  const [enableClosingGatesInput, setEnableClosingGatesInput] = useState<boolean | null>(null);
  const [scopeInput, setScopeInput] = useState<PersistenceScope | null>(null);
  const [executionModeInput, setExecutionModeInput] = useState<ExecutionTopology | null>(null);
  const [modelStrategyInput, setModelStrategyInput] = useState<
    'quota_sipping_flash' | 'hybrid' | 'unconstrained_max' | null
  >(null);
  const [qaRigorInput, setQaRigorInput] = useState<'standard' | 'strict_forensic' | null>(null);
  const [customNotesInput, setCustomNotesInput] = useState<string | null>(null);
  const [isComparisonOpen, setIsComparisonOpen] = useState<boolean>(false);

  const radioRefs = useRef<Record<OnboardingLevel, HTMLButtonElement | null>>({
    level_1_manual: null,
    level_2_exec: null,
    level_3_plan_exec: null,
    level_4_factory: null,
  });

  const prefs = (
    prefData as { agent_onboarding_prefs?: Partial<AgentOnboardingPrefs> } | undefined
  )?.agent_onboarding_prefs;

  const hydratedCast = useMemo(() => resolveEffectiveCastConfig(prefs), [prefs]);

  const activeLevel: OnboardingLevel = levelInput ?? hydratedCast.level;
  const levelDefaults = LEVEL_DEFAULTS[activeLevel];

  const installTicketSkill =
    installTicketSkillInput ??
    (levelInput !== null ? levelDefaults.install_ticket_skill : hydratedCast.install_ticket_skill);
  const installManagerSkill =
    installManagerSkillInput ??
    (levelInput !== null ? levelDefaults.install_manager_skill : hydratedCast.install_manager_skill);
  const planningSubagents =
    planningSubagentsInput ??
    (levelInput !== null ? levelDefaults.planning_subagents : hydratedCast.planning_subagents);
  const enableClosingGates =
    enableClosingGatesInput ??
    (levelInput !== null ? levelDefaults.enable_closing_gates : hydratedCast.enable_closing_gates);
  const scope: PersistenceScope =
    scopeInput ??
    (levelInput !== null ? levelDefaults.persistence_scope : hydratedCast.persistence_scope);
  const executionMode: ExecutionTopology =
    executionModeInput ??
    (levelInput !== null ? levelDefaults.execution_topology : hydratedCast.execution_topology);

  const modelStrategy = modelStrategyInput ?? prefs?.model_strategy ?? 'quota_sipping_flash';
  const qaRigor =
    qaRigorInput ??
    (enableClosingGatesInput !== null
      ? enableClosingGatesInput
        ? 'strict_forensic'
        : 'standard'
      : levelInput !== null
        ? levelDefaults.enable_closing_gates
          ? 'strict_forensic'
          : 'standard'
        : (prefs?.qa_rigor ?? (enableClosingGates ? 'strict_forensic' : 'standard')));
  const customNotes = customNotesInput ?? prefs?.custom_notes ?? '';

  const effectiveCastConfig = useMemo(
    () => ({
      level: activeLevel,
      install_ticket_skill: installTicketSkill,
      install_manager_skill: installManagerSkill,
      planning_subagents: planningSubagents,
      enable_closing_gates: enableClosingGates,
      execution_topology: executionMode,
      persistence_scope: scope,
    }),
    [
      activeLevel,
      installTicketSkill,
      installManagerSkill,
      planningSubagents,
      enableClosingGates,
      executionMode,
      scope,
    ],
  );

  const overrideCount = useMemo(
    () => countLevelOverrides(effectiveCastConfig),
    [effectiveCastConfig],
  );
  const activeLevelMeta = useMemo(
    () => ONBOARDING_LEVEL_META.find((item) => item.level === activeLevel) ?? ONBOARDING_LEVEL_META[3],
    [activeLevel],
  );

  const [isCopied, setIsCopied] = useState<boolean>(false);
  const [saveSuccess, setSaveSuccess] = useState<string | null>(null);
  const [saveError, setSaveError] = useState<string | null>(null);

  const updateMutation = useMutation({
    mutationFn: (updated: AgentOnboardingPrefs) =>
      updateUserPreferences({
        agent_onboarding_prefs: updated,
      }),
    onSuccess: (data) => {
      queryClient.setQueryData(['userPreferences'], data);
      setLevelInput(null);
      setInstallTicketSkillInput(null);
      setInstallManagerSkillInput(null);
      setPlanningSubagentsInput(null);
      setEnableClosingGatesInput(null);
      setScopeInput(null);
      setExecutionModeInput(null);
      setModelStrategyInput(null);
      setQaRigorInput(null);
      setCustomNotesInput(null);
      setSaveSuccess('Preferences saved successfully.');
      setSaveError(null);
      setTimeout(() => {
        setSaveSuccess(null);
      }, 3000);
    },
    onError: (err: unknown) => {
      const msg = err instanceof Error ? err.message : 'Failed to save preferences.';
      setSaveError(msg);
      setSaveSuccess(null);
    },
  });

  const computedPrompt = useMemo(
    () =>
      buildAgentOnboardingPrompt({
        level: activeLevel,
        installTicketSkill,
        installManagerSkill,
        planningSubagents,
        enableClosingGates,
        executionTopology: executionMode,
        persistenceScope: scope,
        scope,
        executionMode,
        modelStrategy,
        qaRigor,
        customNotes,
        projectKey,
      }),
    [
      activeLevel,
      installTicketSkill,
      installManagerSkill,
      planningSubagents,
      enableClosingGates,
      executionMode,
      scope,
      modelStrategy,
      qaRigor,
      customNotes,
      projectKey,
    ],
  );

  const origin =
    typeof window !== 'undefined' ? window.location.origin : 'https://kanban.example.com';
  const llmsUrl = `${origin}/llms.txt${buildCastQueryString(effectiveCastConfig)}`;

  const currentPrefsPayload: AgentOnboardingPrefs = useMemo(
    () => ({
      scope,
      execution_mode: executionMode,
      model_strategy: modelStrategy,
      qa_rigor: qaRigor,
      custom_notes: customNotes,
      level: activeLevel,
      install_ticket_skill: installTicketSkill,
      install_manager_skill: installManagerSkill,
      planning_subagents: planningSubagents,
      enable_closing_gates: enableClosingGates,
      execution_topology: executionMode,
      persistence_scope: scope,
    }),
    [
      scope,
      executionMode,
      modelStrategy,
      qaRigor,
      customNotes,
      activeLevel,
      installTicketSkill,
      installManagerSkill,
      planningSubagents,
      enableClosingGates,
    ],
  );

  useEffect(() => {
    onConfigChange?.({
      prefs: currentPrefsPayload,
      prompt: computedPrompt,
      llmsUrl,
    });
  }, [onConfigChange, currentPrefsPayload, computedPrompt, llmsUrl]);

  const selectLevel = (nextLevel: OnboardingLevel): void => {
    const defaults = LEVEL_DEFAULTS[nextLevel];
    setLevelInput(nextLevel);
    setInstallTicketSkillInput(defaults.install_ticket_skill);
    setInstallManagerSkillInput(defaults.install_manager_skill);
    setPlanningSubagentsInput(defaults.planning_subagents);
    setEnableClosingGatesInput(defaults.enable_closing_gates);
    setExecutionModeInput(defaults.execution_topology);
    setScopeInput(defaults.persistence_scope);
    setQaRigorInput(defaults.enable_closing_gates ? 'strict_forensic' : 'standard');
  };

  const handleResetToLevelDefaults = (): void => {
    selectLevel(activeLevel);
  };

  const handleLevelKeyDown = (
    e: React.KeyboardEvent<HTMLButtonElement>,
    currentIndex: number,
  ): void => {
    const count = ONBOARDING_LEVEL_META.length;
    let targetIndex: number | null = null;
    if (e.key === 'ArrowRight' || e.key === 'ArrowDown') {
      targetIndex = (currentIndex + 1) % count;
    } else if (e.key === 'ArrowLeft' || e.key === 'ArrowUp') {
      targetIndex = (currentIndex - 1 + count) % count;
    } else if (e.key === 'Home') {
      targetIndex = 0;
    } else if (e.key === 'End') {
      targetIndex = count - 1;
    }
    if (targetIndex !== null) {
      e.preventDefault();
      const targetMeta = ONBOARDING_LEVEL_META[targetIndex];
      if (targetMeta) {
        selectLevel(targetMeta.level);
        radioRefs.current[targetMeta.level]?.focus();
      }
    }
  };

  const handleCopy = async (): Promise<void> => {
    const ok = await copyToClipboard(computedPrompt);
    if (ok) {
      setIsCopied(true);
      setTimeout(() => {
        setIsCopied(false);
      }, 2000);
    }
  };

  const handleSave = (): void => {
    updateMutation.mutate(currentPrefsPayload);
  };

  const workflowSettingsHref = projectKey
    ? `/projects/${projectKey}/settings?tab=workflows`
    : '/admin/workflows';

  return (
    <div
      className={`kb-agent-onboarding-card ${compact ? 'kb-agent-onboarding-card--compact' : ''}`.trim()}
      data-testid="agent-onboarding-prompt-card"
    >
      <div className="kb-agent-onboarding-card-header">
        <div className="kb-agent-onboarding-header-main">
          <h3 className="kb-agent-onboarding-title">
            <span>🤖</span> Agent Onboarding Prompt (/llms.txt)
          </h3>
          <p className="kb-agent-onboarding-subtitle">
            Configure how autonomous coding agents (Claude Code, OpenAI Codex, Gemini CLI / Antigravity)
            interact with your codebase. Persistence defaults strictly to your local project folder.
          </p>
        </div>
        <div className="kb-agent-onboarding-header-actions">
          <StudioDocLink
            href="/docs/using-ai-agents-and-runners#guide-e-using-the-local-folder-llmstxt-onboarding-prompt"
            title="Agent Onboarding Documentation"
            testId="agent-onboarding-doc-link"
          />
        </div>
      </div>

      <section className="kb-onboarding-levels-section" aria-labelledby="kb-levels-heading">
        <div className="kb-settings-label-row kb-onboarding-section-header">
          <div className="kb-onboarding-section-title-group">
            <h4 id="kb-levels-heading" className="kb-onboarding-section-title">
              Automation Level
            </h4>
            <FieldHelpHint
              title="Automation Levels and Token Budgets"
              summary="Choose a preset tier from Level 1 (Manual MCP) to Level 4 (Full Software Factory). Selecting a tier sets /llms.txt?level=... parameters while keeping Level 4 defaults clean."
              validValues={[
                { label: 'Level 1', description: 'Manual MCP only, 0 installed skills' },
                { label: 'Level 2', description: 'Guided single-thread ticket execution' },
                { label: 'Level 3', description: 'Planned multi-agent waves with single planner' },
                { label: 'Level 4', description: 'Full software factory with swarm + reality-checker' },
              ]}
              defaultValue="Level 4 (Full Software Factory)"
              docHref="/docs/using-ai-agents-and-runners#automation-levels-and-token-budgets"
              testId="onboarding-levels-help"
            />
          </div>
          {overrideCount > 0 && (
            <span className="kb-customized-badge" data-testid="customized-badge">
              Customized ({overrideCount})
            </span>
          )}
        </div>

        <div
          role="radiogroup"
          aria-label="Automation Level"
          className="kb-level-cards-grid"
          data-testid="onboarding-level-radiogroup"
        >
          {ONBOARDING_LEVEL_META.map((meta, idx) => {
            const isSelected = activeLevel === meta.level;
            return (
              <button
                key={meta.level}
                ref={(el) => {
                  radioRefs.current[meta.level] = el;
                }}
                type="button"
                role="radio"
                aria-checked={isSelected}
                tabIndex={isSelected ? 0 : -1}
                data-testid={`level-card-${meta.level}`}
                className={`kb-level-card ${isSelected ? 'kb-level-card--selected' : ''}`.trim()}
                onClick={() => {
                  selectLevel(meta.level);
                }}
                onKeyDown={(e) => {
                  handleLevelKeyDown(e, idx);
                }}
              >
                <div className="kb-level-card__top">
                  <span className="kb-level-pill">{meta.shortName}</span>
                  <span
                    className={`kb-token-meter kb-token-meter--${String(meta.number)}`}
                    aria-label={`Token budget ${String(meta.number)} of 4`}
                    title={`Token usage: ${String(meta.number)} of 4`}
                  >
                    <span className="kb-token-meter__bar" />
                    <span className="kb-token-meter__bar" />
                    <span className="kb-token-meter__bar" />
                    <span className="kb-token-meter__bar" />
                  </span>
                </div>
                <div className="kb-level-card__title">{meta.label}</div>
                <div className="kb-level-card__summary">{meta.summary}</div>
                <div className="kb-level-card__chips">
                  <span className="kb-spec-chip">{meta.skillsChip}</span>
                  <span className="kb-spec-chip">{meta.fanOutChip}</span>
                  <span className="kb-spec-chip">{meta.gatesChip}</span>
                </div>
              </button>
            );
          })}
        </div>
      </section>

      <section className="kb-comparison-section" aria-label="Level Comparison Matrix">
        <div className="kb-comparison-header-bar">
          <span className="kb-comparison-heading">Compare Levels</span>
          <button
            type="button"
            className="kb-comparison-mobile-toggle"
            aria-expanded={isComparisonOpen}
            aria-controls="kb-level-comparison-panel"
            data-testid="level-comparison-toggle"
            onClick={() => {
              setIsComparisonOpen((prev) => !prev);
            }}
          >
            {isComparisonOpen ? 'Hide Comparison' : 'Compare Levels (1-4)'}
          </button>
        </div>

        <div
          id="kb-level-comparison-panel"
          className={`kb-comparison-table-scroll ${isComparisonOpen ? 'kb-comparison-table-scroll--open' : ''}`.trim()}
          data-testid="level-comparison-container"
        >
          <table className="kb-comparison-table" data-testid="level-comparison-table">
            <thead>
              <tr>
                <th scope="col" className="kb-comparison-sticky-col">
                  Capability
                </th>
                {ONBOARDING_LEVEL_META.map((meta) => {
                  const isSelected = activeLevel === meta.level;
                  return (
                    <th
                      key={meta.level}
                      scope="col"
                      className={isSelected ? 'kb-comparison-col--active' : ''}
                    >
                      <button
                        type="button"
                        className={`kb-comparison-col-btn ${isSelected ? 'kb-comparison-col-btn--active' : ''}`.trim()}
                        aria-pressed={isSelected}
                        data-testid={`comparison-col-${meta.level}`}
                        onClick={() => {
                          selectLevel(meta.level);
                        }}
                      >
                        <span>{meta.shortName}</span>
                        <span className="kb-comparison-col-sub">{meta.label}</span>
                      </button>
                    </th>
                  );
                })}
              </tr>
            </thead>
            <tbody>
              <tr>
                <th scope="row" className="kb-comparison-sticky-col">
                  Token Usage
                </th>
                {ONBOARDING_LEVEL_META.map((meta) => (
                  <td
                    key={meta.level}
                    className={activeLevel === meta.level ? 'kb-comparison-col--active' : ''}
                  >
                    {meta.comparison.tokenUsage}
                  </td>
                ))}
              </tr>
              <tr>
                <th scope="row" className="kb-comparison-sticky-col">
                  Human Intervention
                </th>
                {ONBOARDING_LEVEL_META.map((meta) => (
                  <td
                    key={meta.level}
                    className={activeLevel === meta.level ? 'kb-comparison-col--active' : ''}
                  >
                    {meta.comparison.humanIntervention}
                  </td>
                ))}
              </tr>
              <tr>
                <th scope="row" className="kb-comparison-sticky-col">
                  Workflow Flexibility
                </th>
                {ONBOARDING_LEVEL_META.map((meta) => (
                  <td
                    key={meta.level}
                    className={activeLevel === meta.level ? 'kb-comparison-col--active' : ''}
                  >
                    {meta.comparison.workflowFlexibility}
                  </td>
                ))}
              </tr>
              <tr>
                <th scope="row" className="kb-comparison-sticky-col">
                  Skills Included
                </th>
                {ONBOARDING_LEVEL_META.map((meta) => (
                  <td
                    key={meta.level}
                    className={activeLevel === meta.level ? 'kb-comparison-col--active' : ''}
                  >
                    {meta.comparison.skillsIncluded}
                  </td>
                ))}
              </tr>
              <tr>
                <th scope="row" className="kb-comparison-sticky-col">
                  Sub-Agent Fan-Out
                </th>
                {ONBOARDING_LEVEL_META.map((meta) => (
                  <td
                    key={meta.level}
                    className={activeLevel === meta.level ? 'kb-comparison-col--active' : ''}
                  >
                    {meta.comparison.subagentFanOut}
                  </td>
                ))}
              </tr>
              <tr>
                <th scope="row" className="kb-comparison-sticky-col">
                  Closing Gates
                </th>
                {ONBOARDING_LEVEL_META.map((meta) => (
                  <td
                    key={meta.level}
                    className={activeLevel === meta.level ? 'kb-comparison-col--active' : ''}
                  >
                    {meta.comparison.closingGates}
                  </td>
                ))}
              </tr>
            </tbody>
          </table>
        </div>
      </section>

      <AdvancedSection
        title="Customize Level & Individual Switches"
        activeOverridesCount={overrideCount}
        badgeLabel="Customized"
        testId="customize-level-section"
      >
        <div className="kb-customize-toolbar">
          <div className="kb-onboarding-section-title-group">
            <span className="kb-customize-toolbar-label">
              Fine-tune skills, planning sub-agents, closing gates, and persistence
            </span>
            <FieldHelpHint
              title="Customizing Skills, Subagents, and Closing Gates"
              summary="Override individual switches without abandoning your base level. Any difference from the selected level marks the configuration as Customized."
              defaultValue="Matches selected level defaults"
              docHref="/docs/using-ai-agents-and-runners#customizing-skills-subagents-and-closing-gates"
              testId="customize-level-help"
            />
          </div>
          <button
            type="button"
            className="kb-agent-onboarding-btn kb-agent-onboarding-btn-secondary kb-reset-defaults-btn"
            data-testid="reset-level-defaults-btn"
            disabled={overrideCount === 0}
            onClick={handleResetToLevelDefaults}
          >
            Reset to {activeLevelMeta?.shortName ?? 'Level 4'} defaults
          </button>
        </div>

        <div className="kb-agent-onboarding-grid">
          <div className="kb-agent-onboarding-field">
            <label className="kb-toggle-control" htmlFor="pref-install-ticket-skill">
              <input
                id="pref-install-ticket-skill"
                data-testid="pref-install-ticket-skill"
                type="checkbox"
                checked={installTicketSkill}
                onChange={(e) => {
                  setInstallTicketSkillInput(e.target.checked);
                }}
              />
              <span className="kb-toggle-control__text">
                <span className="kb-agent-onboarding-label">Install kanban-ticket Skill</span>
                <span className="kb-toggle-control__hint">
                  Structured ticket authoring &amp; verification proof templates
                </span>
              </span>
            </label>
          </div>

          <div className="kb-agent-onboarding-field">
            <label className="kb-toggle-control" htmlFor="pref-install-manager-skill">
              <input
                id="pref-install-manager-skill"
                data-testid="pref-install-manager-skill"
                type="checkbox"
                checked={installManagerSkill}
                onChange={(e) => {
                  setInstallManagerSkillInput(e.target.checked);
                }}
              />
              <span className="kb-toggle-control__text">
                <span className="kb-agent-onboarding-label">Install kanban-agent-manager Skill</span>
                <span className="kb-toggle-control__hint">
                  Bounded wave execution and single-gate orchestration
                </span>
              </span>
            </label>
          </div>

          <div className="kb-agent-onboarding-field">
            <div className="kb-settings-label-row">
              <span className="kb-agent-onboarding-label" id="pref-planning-subagents-label">
                Planning Sub-Agents
              </span>
            </div>
            <div
              role="group"
              aria-labelledby="pref-planning-subagents-label"
              className="kb-segmented-group"
              data-testid="pref-planning-subagents"
            >
              {PLANNING_OPTIONS.map((opt) => {
                const active = planningSubagents === opt.value;
                return (
                  <button
                    key={opt.value}
                    type="button"
                    aria-pressed={active}
                    data-testid={`pref-planning-subagents-${opt.value}`}
                    className={`kb-segmented-btn ${active ? 'kb-segmented-btn--active' : ''}`.trim()}
                    onClick={() => {
                      setPlanningSubagentsInput(opt.value);
                    }}
                  >
                    {opt.label}
                  </button>
                );
              })}
            </div>
          </div>

          <div className="kb-agent-onboarding-field">
            <div className="kb-toggle-control-wrap">
              <label className="kb-toggle-control" htmlFor="pref-enable-closing-gates">
                <input
                  id="pref-enable-closing-gates"
                  data-testid="pref-enable-closing-gates"
                  type="checkbox"
                  checked={enableClosingGates}
                  onChange={(e) => {
                    const checked = e.target.checked;
                    setEnableClosingGatesInput(checked);
                    setQaRigorInput(checked ? 'strict_forensic' : 'standard');
                  }}
                />
                <span className="kb-toggle-control__text">
                  <span className="kb-agent-onboarding-label">Closing QA Gates</span>
                  <span className="kb-toggle-control__hint">
                    Require clean-room reality-checker review before Done
                  </span>
                </span>
              </label>
              <a
                href={workflowSettingsHref}
                className="kb-workflow-gate-link"
                data-testid="closing-gates-workflow-link"
              >
                Configure workflow gates
              </a>
            </div>
          </div>

          <div className="kb-agent-onboarding-field">
            <div className="kb-settings-label-row">
              <label htmlFor="pref-scope-select" className="kb-agent-onboarding-label">
                Persistence Scope
              </label>
              <FieldHelpHint
                title="Persistence Scope"
                summary="Controls whether onboarding instructions stay strictly inside the local repository (.agents/skills/ and AGENTS.md) or may touch global user directories."
                validValues={[
                  {
                    label: 'Local project folder only',
                    description: 'Writes only to .agents/skills/ and AGENTS.md (Recommended)',
                  },
                  {
                    label: 'Global workstation directories',
                    description: 'Permits editing ~/.claude, ~/.codex, ~/.gemini, ~/.agents',
                  },
                ]}
                defaultValue="Local project folder only"
                docHref="/docs/using-ai-agents-and-runners#agent-onboarding-prompt-axes"
                forControlId="pref-scope-select"
                testId="pref-scope-help"
              />
            </div>
            <select
              id="pref-scope-select"
              data-testid="pref-scope-select"
              className="kb-agent-onboarding-select"
              value={scope}
              onChange={(e) => {
                setScopeInput(e.target.value as PersistenceScope);
              }}
            >
              <option value="local_only">
                Local project folder only (.agents/skills/ &amp; AGENTS.md) [Default / Recommended]
              </option>
              <option value="global_allowed">
                Global workstation directories (~/.claude, ~/.codex, ~/.gemini, ~/.agents)
              </option>
            </select>
          </div>

          <div className="kb-agent-onboarding-field">
            <div className="kb-settings-label-row">
              <label htmlFor="pref-exec-mode-select" className="kb-agent-onboarding-label">
                Execution Topology
              </label>
              <FieldHelpHint
                title="Execution Topology"
                summary="Selects how coding agents coordinate work: parallel Swarm worktrees, Coordinator + Sub-Agents Teamwork, or a single solo thread."
                validValues={['swarm', 'teamwork', 'single_thread']}
                defaultValue="Multi-Agent Swarm"
                docHref="/docs/using-ai-agents-and-runners#agent-onboarding-prompt-axes"
                forControlId="pref-exec-mode-select"
                testId="pref-exec-mode-help"
              />
            </div>
            <select
              id="pref-exec-mode-select"
              data-testid="pref-exec-mode-select"
              className="kb-agent-onboarding-select"
              value={executionMode}
              onChange={(e) => {
                setExecutionModeInput(e.target.value as ExecutionTopology);
              }}
            >
              <option value="swarm">Multi-Agent Swarm (Parallel Worktree Builders) [Recommended]</option>
              <option value="teamwork">Teamwork (Coordinator + Sub-Agents)</option>
              <option value="single_thread">Single-Threaded Agent (Solo Execution)</option>
            </select>
          </div>

          <div className="kb-agent-onboarding-field">
            <div className="kb-settings-label-row">
              <label htmlFor="pref-model-strat-select" className="kb-agent-onboarding-label">
                Model &amp; Quota Strategy
              </label>
              <FieldHelpHint
                title="Model & Quota Strategy"
                summary="Balances token multiplier efficiency and reasoning depth across Gemini 4 Hydrogen, Hybrid (Carbon/Sonnet + Hydrogen), or Unconstrained MAX."
                validValues={['quota_sipping_flash', 'hybrid', 'unconstrained_max']}
                defaultValue="Gemini 4 Hydrogen / Haiku"
                docHref="/docs/using-ai-agents-and-runners#agent-onboarding-prompt-axes"
                forControlId="pref-model-strat-select"
                testId="pref-model-strat-help"
              />
            </div>
            <select
              id="pref-model-strat-select"
              data-testid="pref-model-strat-select"
              className="kb-agent-onboarding-select"
              value={modelStrategy}
              onChange={(e) => {
                setModelStrategyInput(
                  e.target.value as 'quota_sipping_flash' | 'hybrid' | 'unconstrained_max',
                );
              }}
            >
              <option value="quota_sipping_flash">
                Gemini 4 Hydrogen / Haiku [Recommended / 2x Multiplier]
              </option>
              <option value="hybrid">Balanced Hybrid (Sonnet / Carbon + Hydrogen / Haiku)</option>
              <option value="unconstrained_max">
                Unconstrained Sol MAX / Claude Ultra / Gemini Carbon
              </option>
            </select>
          </div>

          <div className="kb-agent-onboarding-field">
            <div className="kb-settings-label-row">
              <label htmlFor="pref-qa-rigor-select" className="kb-agent-onboarding-label">
                QA &amp; Verification Rigor
              </label>
              <FieldHelpHint
                title="QA & Verification Rigor"
                summary="Sets whether closure requires clean-room forensic reality-checker gating at >=95% coverage or a >=80% baseline."
                validValues={['strict_forensic', 'standard']}
                defaultValue="Clean-Room Forensic reality-checker + >=95% Coverage"
                docHref="/docs/using-ai-agents-and-runners#agent-onboarding-prompt-axes"
                forControlId="pref-qa-rigor-select"
                testId="pref-qa-rigor-help"
              />
            </div>
            <select
              id="pref-qa-rigor-select"
              data-testid="pref-qa-rigor-select"
              className="kb-agent-onboarding-select"
              value={qaRigor}
              onChange={(e) => {
                const nextRigor = e.target.value as 'standard' | 'strict_forensic';
                setQaRigorInput(nextRigor);
              }}
            >
              <option value="strict_forensic">
                Clean-Room Forensic reality-checker + &gt;=95% Coverage [Recommended]
              </option>
              <option value="standard">Pragmatic Baseline (&gt;=80% Unit Coverage)</option>
            </select>
          </div>

          {scope === 'global_allowed' && (
            <Callout variant="warning" compact testId="onboarding-scope-warning">
              <strong>Warning:</strong> Global installation permits modifying system-wide dot-directories
              (~/.claude, ~/.codex, ~/.gemini, ~/.agents). Restricting configuration strictly to the local
              project folder (.agents/skills/ and AGENTS.md) is recommended to prevent workstation-level drift.
            </Callout>
          )}

          <div className="kb-agent-onboarding-field kb-agent-onboarding-field-full">
            <div className="kb-settings-label-row">
              <label htmlFor="pref-custom-notes" className="kb-agent-onboarding-label">
                Custom Instructions / Constraints (Optional, max 4096 chars)
              </label>
              <FieldHelpHint
                title="Custom Instructions / Constraints"
                summary="Optional project-specific guardrails (up to 4096 characters) appended verbatim to the generated onboarding prompt."
                defaultValue="None (empty)"
                docHref="/docs/using-ai-agents-and-runners#agent-onboarding-prompt-axes"
                forControlId="pref-custom-notes"
                testId="pref-custom-notes-help"
              />
            </div>
            <textarea
              id="pref-custom-notes"
              data-testid="pref-custom-notes-input"
              className="kb-agent-onboarding-textarea"
              maxLength={4096}
              placeholder="e.g. Always generate Playwright screenshots for UI changes, never modify production credentials..."
              value={customNotes}
              onChange={(e) => {
                setCustomNotesInput(e.target.value);
              }}
            />
          </div>
        </div>
      </AdvancedSection>

      <div className="kb-agent-onboarding-reconfigure-wrap">
        <Callout variant="tip" compact testId="onboarding-reconfigure-notice">
          Need to adjust later? Tell your agent{' '}
          <code>&quot;point me at the llms.txt at anytime to reconfigure&quot;</code> to switch
          levels, skills, planning sub-agents, or closing gates.
        </Callout>
      </div>

      <div className="kb-agent-onboarding-prompt-box">
        <label htmlFor="prompt-preview" className="kb-agent-onboarding-label">
          Generated Agent Onboarding Prompt
        </label>
        <div
          id="prompt-preview"
          data-testid="agent-onboarding-prompt-preview"
          className="kb-agent-onboarding-prompt-preview"
        >
          {computedPrompt}
        </div>
      </div>

      <div className="kb-agent-onboarding-actions">
        <button
          type="button"
          data-testid="copy-agent-onboarding-prompt-btn"
          className="kb-agent-onboarding-btn kb-agent-onboarding-btn-primary"
          onClick={() => {
            void handleCopy();
          }}
        >
          {isCopied ? 'Copied Prompt!' : '📋 Copy Agent Onboarding Prompt'}
        </button>

        {!hideSaveButton && (
          <button
            type="button"
            data-testid="save-agent-onboarding-prefs-btn"
            className="kb-agent-onboarding-btn kb-agent-onboarding-btn-secondary"
            onClick={handleSave}
            disabled={isLoading || updateMutation.isPending}
          >
            {updateMutation.isPending ? 'Saving...' : '💾 Save Preferences'}
          </button>
        )}
      </div>

      {saveSuccess && (
        <div
          role="status"
          className="kb-agent-onboarding-alert kb-agent-onboarding-alert-success"
          data-testid="onboarding-save-success"
        >
          {saveSuccess}
        </div>
      )}

      {saveError && (
        <div
          role="alert"
          className="kb-agent-onboarding-alert kb-agent-onboarding-alert-error"
          data-testid="onboarding-save-error"
        >
          {saveError}
        </div>
      )}
    </div>
  );
}

export function AgentOnboardingPromptCard(props: AgentOnboardingPromptCardProps): JSX.Element {
  const existingClient = useContext(QueryClientContext);
  const fallbackClient = useMemo(() => {
    if (existingClient) return null;
    return new QueryClient({
      defaultOptions: {
        queries: { retry: false },
      },
    });
  }, [existingClient]);

  if (!existingClient && fallbackClient) {
    return (
      <QueryClientProvider client={fallbackClient}>
        <AgentOnboardingPromptCardInner {...props} />
      </QueryClientProvider>
    );
  }

  return <AgentOnboardingPromptCardInner {...props} />;
}
