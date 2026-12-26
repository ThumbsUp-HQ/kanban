// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import type {
  AgentOnboardingPrefs,
  ExecutionTopology,
  OnboardingLevel,
  PersistenceScope,
  PlanningSubagentsMode,
} from './personalSettingsApi';

export interface OnboardingCastConfig {
  level: OnboardingLevel;
  install_ticket_skill: boolean;
  install_manager_skill: boolean;
  planning_subagents: PlanningSubagentsMode;
  enable_closing_gates: boolean;
  execution_topology: ExecutionTopology;
  persistence_scope: PersistenceScope;
}

export const LEVEL_DEFAULTS: Record<OnboardingLevel, Omit<OnboardingCastConfig, 'level'>> = {
  level_1_manual: {
    install_ticket_skill: false,
    install_manager_skill: false,
    planning_subagents: 'none',
    enable_closing_gates: false,
    execution_topology: 'single_thread',
    persistence_scope: 'local_only',
  },
  level_2_exec: {
    install_ticket_skill: false,
    install_manager_skill: true,
    planning_subagents: 'none',
    enable_closing_gates: false,
    execution_topology: 'single_thread',
    persistence_scope: 'local_only',
  },
  level_3_plan_exec: {
    install_ticket_skill: true,
    install_manager_skill: true,
    planning_subagents: 'single',
    enable_closing_gates: false,
    execution_topology: 'teamwork',
    persistence_scope: 'local_only',
  },
  level_4_factory: {
    install_ticket_skill: true,
    install_manager_skill: true,
    planning_subagents: 'multi',
    enable_closing_gates: true,
    execution_topology: 'swarm',
    persistence_scope: 'local_only',
  },
};

export interface OnboardingLevelMeta {
  level: OnboardingLevel;
  number: 1 | 2 | 3 | 4;
  shortName: string;
  label: string;
  summary: string;
  skillsChip: string;
  fanOutChip: string;
  gatesChip: string;
  comparison: {
    tokenUsage: string;
    humanIntervention: string;
    workflowFlexibility: string;
    skillsIncluded: string;
    subagentFanOut: string;
    closingGates: string;
  };
}

export const ONBOARDING_LEVEL_META: readonly OnboardingLevelMeta[] = [
  {
    level: 'level_1_manual',
    number: 1,
    shortName: 'Level 1',
    label: 'Manual MCP',
    summary: 'Direct MCP access only, with zero installed skills or gates.',
    skillsChip: 'Skills: None',
    fanOutChip: 'Fan-Out: Solo',
    gatesChip: 'Gates: Off',
    comparison: {
      tokenUsage: 'Minimal (1/4)',
      humanIntervention: 'Full Manual',
      workflowFlexibility: 'Ad-hoc MCP',
      skillsIncluded: 'None (MCP only)',
      subagentFanOut: 'None (Solo)',
      closingGates: 'Off',
    },
  },
  {
    level: 'level_2_exec',
    number: 2,
    shortName: 'Level 2',
    label: 'Guided Ticket Execution',
    summary: 'Manager skill guides single-thread execution without planning fan-out.',
    skillsChip: 'Skills: Manager',
    fanOutChip: 'Fan-Out: Solo',
    gatesChip: 'Gates: Off',
    comparison: {
      tokenUsage: 'Low (2/4)',
      humanIntervention: 'Step Check-ins',
      workflowFlexibility: 'Ticket-Guided',
      skillsIncluded: 'kanban-agent-manager',
      subagentFanOut: 'None (Solo)',
      closingGates: 'Off',
    },
  },
  {
    level: 'level_3_plan_exec',
    number: 3,
    shortName: 'Level 3',
    label: 'Planned Multi-Agent Waves',
    summary: 'Ticket and manager skills with single planner sub-agent and teamwork.',
    skillsChip: 'Skills: Ticket + Manager',
    fanOutChip: 'Fan-Out: Teamwork',
    gatesChip: 'Gates: Off',
    comparison: {
      tokenUsage: 'Moderate (3/4)',
      humanIntervention: 'Plan Approval',
      workflowFlexibility: 'Wave-Planned',
      skillsIncluded: 'kanban-ticket, kanban-agent-manager',
      subagentFanOut: 'Single Planner (Teamwork)',
      closingGates: 'Off',
    },
  },
  {
    level: 'level_4_factory',
    number: 4,
    shortName: 'Level 4',
    label: 'Full Software Factory',
    summary: 'Full multi-agent swarm, specialist planning, and reality-checker gates.',
    skillsChip: 'Skills: All + QA',
    fanOutChip: 'Fan-Out: Swarm',
    gatesChip: 'Gates: On',
    comparison: {
      tokenUsage: 'Maximum (4/4)',
      humanIntervention: 'Autonomous',
      workflowFlexibility: 'Full Factory',
      skillsIncluded: 'kanban-ticket, kanban-agent-manager, reality-checker',
      subagentFanOut: 'Multi-Specialist (Swarm)',
      closingGates: 'Strict reality-checker QA Gate',
    },
  },
];

export const RECONFIGURE_REMINDER =
  'Point me at /llms.txt at any time to reconfigure your automation level (Levels 1-4), skills, planning specialists, or closing gates.';

const ORDERED_CAST_OVERRIDES: readonly (keyof Omit<OnboardingCastConfig, 'level'>)[] = [
  'install_ticket_skill',
  'install_manager_skill',
  'planning_subagents',
  'enable_closing_gates',
  'execution_topology',
  'persistence_scope',
];

export function resolveEffectiveCastConfig(
  prefs?: Partial<AgentOnboardingPrefs> | null,
): OnboardingCastConfig {
  let level: OnboardingLevel;
  let base: Omit<OnboardingCastConfig, 'level'>;

  if (prefs?.level != null && prefs.level in LEVEL_DEFAULTS) {
    level = prefs.level;
    base = { ...LEVEL_DEFAULTS[level] };
  } else {
    if (prefs?.qa_rigor === 'strict_forensic' || prefs?.execution_mode === 'swarm' || !prefs) {
      level = 'level_4_factory';
    } else if (prefs.execution_mode === 'teamwork') {
      level = 'level_3_plan_exec';
    } else {
      level = 'level_2_exec';
    }
    const defaults = LEVEL_DEFAULTS[level];
    base = {
      ...defaults,
      execution_topology: prefs?.execution_topology ?? prefs?.execution_mode ?? defaults.execution_topology,
      persistence_scope: prefs?.persistence_scope ?? prefs?.scope ?? defaults.persistence_scope,
      enable_closing_gates:
        prefs?.enable_closing_gates ??
        (prefs?.qa_rigor ? prefs.qa_rigor === 'strict_forensic' : defaults.enable_closing_gates),
    };
  }

  return {
    level,
    install_ticket_skill: prefs?.install_ticket_skill ?? base.install_ticket_skill,
    install_manager_skill: prefs?.install_manager_skill ?? base.install_manager_skill,
    planning_subagents: prefs?.planning_subagents ?? base.planning_subagents,
    enable_closing_gates: prefs?.enable_closing_gates ?? base.enable_closing_gates,
    execution_topology: prefs?.execution_topology ?? base.execution_topology,
    persistence_scope: prefs?.persistence_scope ?? base.persistence_scope,
  };
}

export function countLevelOverrides(config: OnboardingCastConfig): number {
  const defaults = LEVEL_DEFAULTS[config.level];
  let count = 0;
  for (const field of ORDERED_CAST_OVERRIDES) {
    if (config[field] !== defaults[field]) {
      count += 1;
    }
  }
  return count;
}

export function buildCastQueryString(castConfig?: Partial<OnboardingCastConfig> | null): string {
  if (!castConfig) {
    return '';
  }
  const level: OnboardingLevel =
    castConfig.level && castConfig.level in LEVEL_DEFAULTS ? castConfig.level : 'level_4_factory';
  const levelDefaults = LEVEL_DEFAULTS[level];
  const resolved: OnboardingCastConfig = {
    level,
    install_ticket_skill: castConfig.install_ticket_skill ?? levelDefaults.install_ticket_skill,
    install_manager_skill: castConfig.install_manager_skill ?? levelDefaults.install_manager_skill,
    planning_subagents: castConfig.planning_subagents ?? levelDefaults.planning_subagents,
    enable_closing_gates: castConfig.enable_closing_gates ?? levelDefaults.enable_closing_gates,
    execution_topology: castConfig.execution_topology ?? levelDefaults.execution_topology,
    persistence_scope: castConfig.persistence_scope ?? levelDefaults.persistence_scope,
  };

  const factoryDefaults = LEVEL_DEFAULTS.level_4_factory;
  if (
    resolved.level === 'level_4_factory' &&
    ORDERED_CAST_OVERRIDES.every((field) => resolved[field] === factoryDefaults[field])
  ) {
    return '';
  }

  const parts: string[] = [`level=${resolved.level}`];
  for (const field of ORDERED_CAST_OVERRIDES) {
    const val = resolved[field];
    if (val !== levelDefaults[field]) {
      parts.push(`${field}=${String(val)}`);
    }
  }
  return `?${parts.join('&')}`;
}

export interface AgentOnboardingPromptOptions {
  origin?: string | undefined;
  scope?: PersistenceScope | undefined;
  executionMode?: ExecutionTopology | undefined;
  modelStrategy?: ('quota_sipping_flash' | 'hybrid' | 'unconstrained_max') | undefined;
  qaRigor?: ('standard' | 'strict_forensic') | undefined;
  customNotes?: string | undefined;
  projectKey?: string | undefined;
  level?: OnboardingLevel | undefined;
  installTicketSkill?: boolean | undefined;
  installManagerSkill?: boolean | undefined;
  planningSubagents?: PlanningSubagentsMode | undefined;
  enableClosingGates?: boolean | undefined;
  executionTopology?: ExecutionTopology | undefined;
  persistenceScope?: PersistenceScope | undefined;
  includeReconfigureReminder?: boolean | undefined;
}

export function buildAgentOnboardingPrompt(options: AgentOnboardingPromptOptions = {}): string {
  const origin =
    options.origin ??
    (typeof window !== 'undefined' ? window.location.origin : 'https://kanban.example.com');
  const hasLevelOrCastOptions =
    options.level !== undefined ||
    options.installTicketSkill !== undefined ||
    options.installManagerSkill !== undefined ||
    options.planningSubagents !== undefined ||
    options.enableClosingGates !== undefined ||
    options.executionTopology !== undefined ||
    options.persistenceScope !== undefined;

  let queryString = '';
  let effectiveScope: PersistenceScope = options.persistenceScope ?? options.scope ?? 'local_only';
  let effectiveExecMode: ExecutionTopology | undefined =
    options.executionTopology ?? options.executionMode;

  if (hasLevelOrCastOptions) {
    const level: OnboardingLevel = options.level ?? 'level_4_factory';
    const defaults = LEVEL_DEFAULTS[level];
    const castConfig: OnboardingCastConfig = {
      level,
      install_ticket_skill: options.installTicketSkill ?? defaults.install_ticket_skill,
      install_manager_skill: options.installManagerSkill ?? defaults.install_manager_skill,
      planning_subagents: options.planningSubagents ?? defaults.planning_subagents,
      enable_closing_gates: options.enableClosingGates ?? defaults.enable_closing_gates,
      execution_topology: options.executionTopology ?? options.executionMode ?? defaults.execution_topology,
      persistence_scope: options.persistenceScope ?? options.scope ?? defaults.persistence_scope,
    };
    queryString = buildCastQueryString(castConfig);
    effectiveScope = castConfig.persistence_scope;
    effectiveExecMode = castConfig.execution_topology;
  }

  const projectKey = options.projectKey;
  const projectClause = projectKey ? ` for project ${projectKey}` : '';

  let scopeClause: string;
  if (effectiveScope === 'local_only') {
    scopeClause =
      'save my preferences strictly to the local project folder (.agents/skills/ and AGENTS.md) - ' +
      'do NOT modify global home/system directories (~/.claude, ~/.codex, ~/.gemini, ~/.agents) ' +
      'unless I explicitly request global installation.';
  } else {
    scopeClause =
      'save my preferences to both the local project folder and global workstation directories ' +
      '(~/.claude, ~/.codex, ~/.gemini, ~/.agents).';
  }

  const execLabel =
    effectiveExecMode === 'single_thread'
      ? 'Single-Thread'
      : effectiveExecMode === 'teamwork'
        ? 'Teamwork'
        : effectiveExecMode === 'swarm'
          ? 'Swarm'
          : undefined;

  const modelLabel =
    options.modelStrategy === 'quota_sipping_flash'
      ? 'Gemini 4 Hydrogen'
      : options.modelStrategy === 'hybrid'
        ? 'Hybrid'
        : options.modelStrategy === 'unconstrained_max'
          ? 'Unconstrained Sol MAX / Claude Ultra'
          : undefined;

  const qaLabel =
    options.qaRigor === 'standard'
      ? 'Standard'
      : options.qaRigor === 'strict_forensic'
        ? 'Strict Forensic reality-checker'
        : undefined;

  let interviewClause: string;
  if (execLabel || modelLabel || qaLabel) {
    const execDesc = execLabel ? `default: ${execLabel}` : 'Single-Thread, Teamwork, or Swarm';
    const modelDesc = modelLabel
      ? `default: ${modelLabel}`
      : 'Gemini 4 Hydrogen, Hybrid, or Unconstrained Sol MAX / Claude Ultra';
    const qaDesc = qaLabel ? `default: ${qaLabel}` : 'Standard or Strict Forensic';
    interviewClause = `interview me on Execution Mode (${execDesc}), Model/Quota Strategy (${modelDesc}), and QA Rigor (${qaDesc})`;
  } else {
    interviewClause =
      'interview me on Execution Mode (Single-Thread, Teamwork, or Swarm), ' +
      'Model/Quota Strategy (Gemini 4 Hydrogen, Hybrid, or Unconstrained Sol MAX / Claude Ultra), ' +
      'and QA Rigor';
  }

  let prompt = `Read ${origin}/llms.txt${queryString}, learn 👍kanban's ticket workflow${projectClause}, ${interviewClause}, and ${scopeClause}`;

  if (options.customNotes && options.customNotes.trim().length > 0) {
    prompt += ` Notes: ${options.customNotes.trim()}`;
  }

  if (hasLevelOrCastOptions || options.includeReconfigureReminder) {
    prompt += ` ${RECONFIGURE_REMINDER}`;
  }

  return prompt;
}
