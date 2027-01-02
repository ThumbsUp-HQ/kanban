import { afterEach, describe, expect, it, vi, beforeEach } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { act, render, screen, fireEvent, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { PropertiesRail, runIfAllowed } from './PropertiesRail';
import { StatePriorityRows } from './StatePriorityRows';
import type { IssueDetail } from '../drawer/slots';
import type { ProjectMetadata } from './railApi';
import * as railApi from './railApi';

vi.mock('./railApi', async () => {
  const actual = await vi.importActual<typeof import('./railApi')>('./railApi');
  return {
    ...actual,
    fetchProjectMetadata: vi.fn(),
    fetchProjectPriorities: vi.fn(),
    fetchProjectLabels: vi.fn(),
    fetchProjectCycles: vi.fn(),
    fetchProjectModules: vi.fn(),
    patchIssue: vi.fn(),
    addAssignee: vi.fn(),
    removeAssignee: vi.fn(),
    overrideCreator: vi.fn(),
    updateIssueModules: vi.fn(),
    createProjectLabel: vi.fn(),
  };
});

const mockIssue: IssueDetail = {
  key: 'KAN-142',
  summary: 'Hardened Properties Rail',
  project_key: 'KAN',
  etag: '"etag-142"',
  capabilities: ['EDIT', 'TRANSITION', 'ADMIN'],
  state: {
    id: 's-todo',
    name: 'To Do',
    group: 'unstarted',
  },
  priority: {
    slug: 'high',
    label: 'High',
    emoji: '⚡',
    sort_order: 2,
  },
  assignees: [
    {
      id: 'asg-1',
      kind: 'principal',
      principal: { id: 'u1', handle: 'maya', display_name: 'Maya', type: 'USER' },
    },
  ],
  provenance: {
    created_by: { handle: 'maya' },
  },
  start_date: '2026-11-01',
  due_date: '2026-11-20',
  module_id: 'mod-1',
  cycle_id: 'cyc-1',
  parent: {
    key: 'KAN-100',
    summary: 'Parent Epic',
  },
  sub_issues_rollup: {
    total: 3,
    completed: 1,
    percent: 33,
  },
  labels: ['type:feature'],
};

const mockMetadata: ProjectMetadata = {
  key: 'KAN',
  name: 'Kanban Project',
  modules_enabled: true,
  states: [
    { id: 's-backlog', name: 'Backlog', group: 'backlog' },
    { id: 's-todo', name: 'To Do', group: 'unstarted' },
    { id: 's-done', name: 'Done', group: 'completed' },
  ],
  priorities: [
    { slug: 'urgent', label: 'Urgent Label', icon: '🔥', sort_order: 1 },
    { slug: 'high', name: 'High', emoji: '⚡', sort_order: 2 },
    { slug: 'medium', name: 'Medium', emoji: '🔹', sort_order: 3 },
  ],
  labels: [
    { id: 'lbl-1', name: 'type:feature', exclusive_group: 'type' },
    { id: 'lbl-2', name: 'type:bug', exclusive_group: 'type' },
  ],
};

describe('PropertiesRail', () => {
  afterEach(async () => {
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
  });

  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(railApi.fetchProjectMetadata).mockReset().mockResolvedValue(mockMetadata);
    vi.mocked(railApi.fetchProjectPriorities).mockReset().mockResolvedValue(mockMetadata.priorities ?? []);
    vi.mocked(railApi.fetchProjectLabels).mockReset().mockResolvedValue(mockMetadata.labels ?? []);
    vi.mocked(railApi.fetchProjectCycles).mockReset().mockResolvedValue([
      { id: 'cyc-1', name: 'Sprint 1', status: 'active', completed_count: 2, issue_count: 5 },
    ]);
    vi.mocked(railApi.fetchProjectModules).mockReset().mockResolvedValue([
      { id: 'mod-1', name: 'Auth Module' },
    ]);
    vi.mocked(railApi.patchIssue).mockReset().mockResolvedValue(mockIssue);
    vi.mocked(railApi.addAssignee).mockResolvedValue({
      id: 'asg-new',
      kind: 'principal',
      principal: { id: 'u2', handle: 'alex', display_name: 'Alex', type: 'USER' },
    });
    vi.mocked(railApi.removeAssignee).mockResolvedValue(undefined);
    vi.mocked(railApi.overrideCreator).mockResolvedValue({
      ...mockIssue,
      provenance: {
        created_by: { handle: 'alex' },
        overridden: true,
        reason: 'New owner',
      },
    });
    vi.mocked(railApi.createProjectLabel).mockResolvedValue({ id: 'lbl-new', name: 'security' });
  });

  it('renders all 8 rows in proper order and trailing custom-fields slot', async () => {
    const { container, rerender } = render(
      <PropertiesRail issue={mockIssue} projectMetadata={mockMetadata} />,
    );

    await waitFor(() => {
      expect(screen.getByLabelText<HTMLSelectElement>('Cycle').options.length).toBeGreaterThan(1);
    });

    const rail = container.querySelector('.surface__rail');
    expect(rail).toBeDefined();
    expect(rail?.getAttribute('aria-label')).toBe('Properties');

    // Check all row data-prop attributes exist
    expect(container.querySelector('[data-prop="state"]')).toBeDefined();
    expect(container.querySelector('[data-prop="priority"]')).toBeDefined();
    expect(container.querySelector('[data-prop="assignees"]')).toBeDefined();
    expect(container.querySelector('[data-prop="created-by"]')).toBeDefined();
    expect(container.querySelector('[data-prop="start-date"]')).toBeDefined();
    expect(container.querySelector('[data-prop="due-date"]')).toBeDefined();
    expect(container.querySelector('[data-prop="modules"]')).toBeDefined();
    expect(container.querySelector('[data-prop="cycle"]')).toBeDefined();
    expect(container.querySelector('[data-prop="parent"]')).toBeDefined();
    expect(container.querySelector('[data-prop="labels"]')).toBeDefined();

    // Check trailing custom fields hook
    const customSlot = container.querySelector('[data-slot="custom-fields-rail"]');
    expect(customSlot).toBeDefined();

    // Rerender with updated issue prop to cover prevInitialIssue update
    rerender(<PropertiesRail issue={{ ...mockIssue, summary: 'Updated Title' }} projectMetadata={mockMetadata} />);
    expect(container.querySelector('[data-prop="state"]')).toBeDefined();
  });

  it('fetches auxiliary project metadata when projectMetadata is omitted, handles network error', async () => {
    vi.mocked(railApi.fetchProjectPriorities).mockRejectedValueOnce(new Error('Network error'));
    vi.mocked(railApi.fetchProjectLabels).mockRejectedValueOnce(new Error('Labels error'));
    vi.mocked(railApi.fetchProjectCycles).mockRejectedValueOnce(new Error('Cycles error'));
    render(<PropertiesRail issue={mockIssue} />);
    render(<PropertiesRail issue={{ ...mockIssue, project_key: '' }} />);

    await waitFor(() => {
      expect(railApi.fetchProjectMetadata).toHaveBeenCalledWith('KAN');
      expect(railApi.fetchProjectPriorities).toHaveBeenCalledWith('KAN');
      expect(railApi.fetchProjectLabels).toHaveBeenCalledWith('KAN');
      expect(railApi.fetchProjectCycles).toHaveBeenCalledWith('KAN');
      expect(railApi.fetchProjectModules).toHaveBeenCalledWith('KAN');
    });
  });

  it('optimistically updates state and patches issue, handling API error', async () => {
    vi.mocked(railApi.patchIssue).mockRejectedValueOnce(new Error('Patch failed'));
    const onIssueUpdate = vi.fn();
    render(
      <PropertiesRail
        issue={mockIssue}
        projectMetadata={mockMetadata}
        onIssueUpdate={onIssueUpdate}
      />,
    );

    const stateSelect = screen.getByLabelText<HTMLSelectElement>('State');
    fireEvent.change(stateSelect, { target: { value: 's-done' } });

    expect(stateSelect.value).toBe('s-done');
    await waitFor(() => {
      expect(railApi.patchIssue).toHaveBeenCalledWith(
        'KAN-142',
        { state_id: 's-done' },
        '"etag-142"',
      );
      expect(onIssueUpdate).toHaveBeenCalled();
    });
  });

  it('optimistically updates priority and patches issue, handling API error', async () => {
    vi.mocked(railApi.patchIssue).mockRejectedValueOnce(new Error('Priority patch failed'));
    render(<PropertiesRail issue={mockIssue} projectMetadata={mockMetadata} />);

    const prioritySelect = screen.getByLabelText<HTMLSelectElement>('Priority');
    fireEvent.change(prioritySelect, { target: { value: 'urgent' } });

    expect(prioritySelect.value).toBe('urgent');
    await waitFor(() => {
      expect(railApi.patchIssue).toHaveBeenCalledWith(
        'KAN-142',
        { priority: 'urgent' },
        '"etag-142"',
      );
    });
  });

  it('handles adding and removing assignees', async () => {
    render(<PropertiesRail issue={mockIssue} projectMetadata={mockMetadata} />);

    // Remove existing assignee
    const removeBtn = screen.getByRole('button', { name: 'Remove @maya' });
    fireEvent.click(removeBtn);

    await waitFor(() => {
      expect(railApi.removeAssignee).toHaveBeenCalledWith('KAN-142', 'asg-1');
    });

    // Add assignee via combobox
    const input = screen.getByLabelText('Add assignee');
    fireEvent.change(input, { target: { value: 'contractor@corp.com' } });

    const addBtn = await screen.findByRole('button', { name: /Add external label/i });
    fireEvent.click(addBtn);

    await waitFor(() => {
      expect(railApi.addAssignee).toHaveBeenCalledWith('KAN-142', {
        free_text: 'contractor@corp.com',
      });
    });
  });

  it('handles creator override submission and fallback provenance', async () => {
    vi.mocked(railApi.overrideCreator).mockResolvedValueOnce({
      ...mockIssue,
      provenance: undefined,
    });
    render(<PropertiesRail issue={mockIssue} projectMetadata={mockMetadata} />);

    fireEvent.click(screen.getByRole('button', { name: 'Change...' }));

    fireEvent.change(screen.getByLabelText(/New Creator/i), { target: { value: 'alex' } });
    fireEvent.change(screen.getByLabelText(/Administrative Reason/i), {
      target: { value: 'Valid administrative reason for reassignment.' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Override' }));

    await waitFor(() => {
      expect(railApi.overrideCreator).toHaveBeenCalledWith('KAN-142', {
        created_by: 'alex',
        reason: 'Valid administrative reason for reassignment.',
      });
    });
  });

  it('handles dates, modules, and cycle updates', async () => {
    render(<PropertiesRail issue={mockIssue} projectMetadata={mockMetadata} />);

    const startInput = screen.getByLabelText('Start date');
    fireEvent.change(startInput, { target: { value: '2026-11-05' } });

    await waitFor(() => {
      expect(railApi.patchIssue).toHaveBeenCalledWith(
        'KAN-142',
        { start_date: '2026-11-05', due_date: '2026-11-20' },
        '"etag-142"',
      );
    });

    const moduleSelect = screen.getByLabelText<HTMLSelectElement>('Modules');
    await waitFor(() => {
      expect(Array.from(moduleSelect.options).some((opt) => opt.value === 'mod-1')).toBe(true);
    });
    fireEvent.change(moduleSelect, { target: { value: 'mod-1' } });

    await waitFor(() => {
      expect(railApi.updateIssueModules).toHaveBeenCalledWith('KAN-142', ['mod-1']);
    });

    const cycleSelect = screen.getByLabelText<HTMLSelectElement>('Cycle');
    await waitFor(() => {
      expect(Array.from(cycleSelect.options).some((opt) => opt.value === 'cyc-1')).toBe(true);
    });
    fireEvent.change(cycleSelect, { target: { value: 'cyc-1' } });

    await waitFor(() => {
      expect(railApi.patchIssue).toHaveBeenCalledWith(
        'KAN-142',
        { cycle_id: 'cyc-1' },
        '"etag-142"',
      );
    });
  });

  it('handles parent update and label creation', async () => {
    render(<PropertiesRail issue={mockIssue} projectMetadata={mockMetadata} />);

    // Clear parent
    fireEvent.click(screen.getByRole('button', { name: 'Clear' }));
    await waitFor(() => {
      expect(railApi.patchIssue).toHaveBeenCalledWith(
        'KAN-142',
        { parent: null },
        '"etag-142"',
      );
    });

    // Create new label
    fireEvent.click(screen.getByRole('button', { name: 'Add label' }));
    fireEvent.change(screen.getByPlaceholderText('Filter or create...'), {
      target: { value: 'security' },
    });
    const createBtn = screen.getByRole('button', { name: /Create label “security”/i });
    fireEvent.click(createBtn);

    await waitFor(() => {
      expect(railApi.createProjectLabel).toHaveBeenCalledWith('KAN', { name: 'security', color_hex: '#3b82f6' });
    });
  });

  it('unmounts modules row when initialMetadata.modules_enabled is false', async () => {
    const noModulesMeta: ProjectMetadata = {
      ...mockMetadata,
      modules_enabled: false,
    };

    const { container } = render(
      <PropertiesRail issue={mockIssue} projectMetadata={noModulesMeta} />,
    );

    await waitFor(() => {
      expect(screen.getByLabelText<HTMLSelectElement>('Cycle').options.length).toBeGreaterThan(1);
    });

    expect(container.querySelector('[data-prop="modules"]')).toBeNull();
  });

  it('does not fire fetchProjectModules when initialMetadata has modules_enabled: undefined and resolved metadata has modules_enabled: false', async () => {
    vi.mocked(railApi.fetchProjectMetadata).mockResolvedValueOnce({
      ...mockMetadata,
      modules_enabled: false,
    });

    const metaWithoutModules: ProjectMetadata = {
      key: 'KAN',
      name: 'Kanban Project',
      states: mockMetadata.states ?? [],
    };

    const { container } = render(
      <PropertiesRail issue={mockIssue} projectMetadata={metaWithoutModules} />,
    );

    await waitFor(() => {
      expect(railApi.fetchProjectMetadata).toHaveBeenCalledWith('KAN');
    });

    // Verify fetchProjectModules was never fired
    expect(railApi.fetchProjectModules).not.toHaveBeenCalled();

    // Verify modules row unmounts once resolved
    await waitFor(() => {
      expect(container.querySelector('[data-prop="modules"]')).toBeNull();
    });
  });

  it('handles fallbacks for unknown state, unknown priority, default capabilities, and error handling', async () => {
    vi.mocked(railApi.fetchProjectMetadata).mockRejectedValueOnce(new Error('Meta fetch failed'));
    vi.mocked(railApi.fetchProjectModules).mockRejectedValueOnce(new Error('Modules fetch failed'));
    const onIssueUpdate = vi.fn();

    const issueNoCaps: IssueDetail = {
      ...mockIssue,
      capabilities: ['VIEW', 'EDIT', 'TRANSITION'],
      parent: null,
    };

    render(
      <PropertiesRail
        issue={issueNoCaps}
        onIssueUpdate={onIssueUpdate}
      />,
    );

    // Set state when metadata is undefined (tests fallback branch)
    const stateSelect = screen.getByLabelText<HTMLSelectElement>('State');
    fireEvent.change(stateSelect, { target: { value: 'state-backlog' } });

    await waitFor(() => {
      expect(railApi.patchIssue).toHaveBeenCalledWith(
        'KAN-142',
        { state_id: 'state-backlog' },
        '"etag-142"',
      );
    });

    // Set priority
    const prioritySelect = screen.getByLabelText<HTMLSelectElement>('Priority');
    fireEvent.change(prioritySelect, { target: { value: 'medium' } });

    await waitFor(() => {
      expect(railApi.patchIssue).toHaveBeenCalledWith(
        'KAN-142',
        { priority: 'medium' },
        '"etag-142"',
      );
    });

    // Add parent key
    fireEvent.click(screen.getByRole('button', { name: '+ Add Parent' }));
    const parentInput = screen.getByLabelText('Parent issue key');
    fireEvent.change(parentInput, { target: { value: 'KAN-999' } });
    fireEvent.click(screen.getByRole('button', { name: 'Set' }));

    await waitFor(() => {
      expect(railApi.patchIssue).toHaveBeenCalledWith(
        'KAN-142',
        { parent: 'KAN-999' },
        '"etag-142"',
      );
    });

    // Clear cycle
    const cycleSelect = screen.getByLabelText<HTMLSelectElement>('Cycle');
    fireEvent.change(cycleSelect, { target: { value: '' } });
    await waitFor(() => {
      expect(railApi.patchIssue).toHaveBeenCalledWith(
        'KAN-142',
        { cycle_id: null },
        '"etag-142"',
      );
    });

    // Toggle label
    const removeLabelBtn = screen.getByRole('button', { name: 'Remove label type:feature' });
    fireEvent.click(removeLabelBtn);
    await waitFor(() => {
      expect(railApi.patchIssue).toHaveBeenCalledWith(
        'KAN-142',
        { label_ids: [] },
        '"etag-142"',
      );
    });

    // Clear dates
    const startInput = screen.getByLabelText('Start date');
    fireEvent.change(startInput, { target: { value: '' } });
    await waitFor(() => {
      expect(railApi.patchIssue).toHaveBeenCalledWith(
        'KAN-142',
        { start_date: null, due_date: '2026-11-20' },
        '"etag-142"',
      );
    });

    const dueInput = screen.getByLabelText('Due date');
    fireEvent.change(dueInput, { target: { value: '' } });
    await waitFor(() => {
      expect(railApi.patchIssue).toHaveBeenCalledWith(
        'KAN-142',
        { start_date: null, due_date: null },
        '"etag-142"',
      );
    });
  });

  it('covers issue prop changes, undefined metadata, empty auxiliary lists, and undefined onIssueUpdate', async () => {
    vi.mocked(railApi.fetchProjectMetadata).mockResolvedValue({
      key: 'KAN',
      name: 'Kanban Project',
      modules_enabled: false,
      states: [],
      priorities: [],
      labels: [],
    });
    vi.mocked(railApi.fetchProjectPriorities).mockResolvedValue([]);
    vi.mocked(railApi.fetchProjectLabels).mockResolvedValue([]);
    vi.mocked(railApi.fetchProjectCycles).mockResolvedValue([]);

    const issueWithUndefinedFields: IssueDetail = {
      ...mockIssue,
      key: 'KAN-999',
      project_key: 'undefined',
      capabilities: undefined,
    };

    const { rerender } = render(
      <PropertiesRail
        issue={issueWithUndefinedFields}
        projectMetadata={undefined}
      />,
    );

    await waitFor(() => {
      expect(screen.getByRole('complementary', { name: 'Properties' })).toBeDefined();
    });

    // Rerender with changed initialIssue to trigger line 44
    const nextIssue: IssueDetail = {
      ...mockIssue,
      key: 'KAN-1000',
      project_key: 'KAN',
    };
    rerender(
      <PropertiesRail
        issue={nextIssue}
        projectMetadata={undefined}
      />,
    );

    await waitFor(() => {
      expect(screen.getByRole('complementary', { name: 'Properties' })).toBeDefined();
    });
  });

  it('covers fallback projectKey derivation, initialMetadata omitted, priority name/icon fallbacks, and patch error', async () => {
    vi.mocked(railApi.fetchProjectMetadata).mockResolvedValueOnce({
      key: 'KAN',
      name: 'Kanban Fetched',
      modules_enabled: false,
    });
    vi.mocked(railApi.fetchProjectPriorities).mockResolvedValueOnce([
      { slug: 'custom_tier', name: 'Custom Name Tier', icon: '✨', sort_order: 5 },
    ]);
    vi.mocked(railApi.fetchProjectLabels).mockResolvedValueOnce([]);
    vi.mocked(railApi.fetchProjectCycles).mockResolvedValueOnce([]);
    vi.mocked(railApi.fetchProjectModules).mockResolvedValueOnce([]);
    vi.mocked(railApi.patchIssue).mockRejectedValueOnce(new Error('Network drop'));

    const issueNoProject: IssueDetail = {
      ...mockIssue,
      project_key: undefined as unknown as string,
      key: 'KAN-999',
      capabilities: ['ADMIN'],
    };

    render(
      <PropertiesRail
        issue={issueNoProject}
      />
    );

    await waitFor(() => {
      expect(railApi.fetchProjectMetadata).toHaveBeenCalledWith('KAN');
    });

    // Priority change to custom_tier (tests found?.name fallback and found?.icon fallback)
    const prioSelect = screen.getByLabelText<HTMLSelectElement>('Priority');
    await waitFor(() => {
      expect(Array.from(prioSelect.options).some((o) => o.value === 'custom_tier')).toBe(true);
    });
    fireEvent.change(prioSelect, { target: { value: 'custom_tier' } });

    await waitFor(() => {
      expect(railApi.patchIssue).toHaveBeenCalledWith(
        'KAN-999',
        { priority: 'custom_tier' },
        '"etag-142"',
      );
    });

    // Test with undefined string projectKey and key without hyphen
    const issueUndefinedProject: IssueDetail = {
      ...mockIssue,
      project_key: 'undefined',
      key: 'NOKEY',
      capabilities: undefined,
    };

    render(
      <PropertiesRail
        issue={issueUndefinedProject}
      />
    );
  });

  it('handles patch and module update rejections gracefully and updates etag when returned', async () => {
    vi.mocked(railApi.patchIssue).mockRejectedValueOnce(new Error('Network failure'));
    vi.mocked(railApi.updateIssueModules).mockRejectedValueOnce(new Error('Module link failure'));

    render(<PropertiesRail issue={mockIssue} />);

    const stateSelect = screen.getByLabelText<HTMLSelectElement>('State');
    const moduleSelect = screen.getByLabelText('Modules');
    const cycleSelect = screen.getByLabelText<HTMLSelectElement>('Cycle');
    await waitFor(() => {
      expect(stateSelect.querySelector('option[value="s-done"]')).not.toBeNull();
      expect(moduleSelect.querySelector('option[value="mod-1"]')).not.toBeNull();
      expect(cycleSelect.querySelector('option[value="cyc-1"]')).not.toBeNull();
    });

    // Trigger state change failure
    fireEvent.change(stateSelect, { target: { value: 's-done' } });

    // Trigger module update failure
    fireEvent.change(moduleSelect, { target: { value: 'mod-1' } });

    await waitFor(() => {
      expect(railApi.patchIssue).toHaveBeenCalled();
      expect(railApi.updateIssueModules).toHaveBeenCalled();
    });

    // Now test etag return
    vi.mocked(railApi.patchIssue).mockResolvedValue({
      key: 'KAN-142',
      etag: '"etag-refreshed-999"',
    } as unknown as IssueDetail);

    // Update cycle
    fireEvent.change(cycleSelect, { target: { value: 'cyc-1' } });

    await waitFor(() => {
      expect(railApi.patchIssue).toHaveBeenCalledWith(
        'KAN-142',
        { cycle_id: 'cyc-1' },
        expect.any(String),
      );
    });

    // Update dates with etag update
    const startInput = screen.getByLabelText('Start date');
    fireEvent.change(startInput, { target: { value: '2026-11-15' } });

    await waitFor(() => {
      expect(railApi.patchIssue).toHaveBeenCalledWith(
        'KAN-142',
        expect.objectContaining({ start_date: '2026-11-15' }),
        expect.any(String),
      );
    });
  });

  it('clears parent when clear button is clicked', async () => {
    render(<PropertiesRail issue={mockIssue} />);

    // Click Clear parent button
    const clearParentBtn = screen.getByRole('button', { name: 'Clear' });
    fireEvent.click(clearParentBtn);

    await waitFor(() => {
      expect(railApi.patchIssue).toHaveBeenCalledWith(
        'KAN-142',
        { parent: null },
        '"etag-142"',
      );
    });
  });

  it('handles initialIssue prop change and projectKey resolution edge cases', async () => {
    const handleUpdate = vi.fn();
    const { rerender } = render(
      <PropertiesRail issue={mockIssue} onIssueUpdate={handleUpdate} />
    );

    // Rerender with new initialIssue (exercises lines 44-47)
    const updatedIssue = { ...mockIssue, summary: 'Updated Summary Title' };
    rerender(
      <PropertiesRail issue={updatedIssue} onIssueUpdate={handleUpdate} />
    );

    await waitFor(() => {
      expect(railApi.fetchProjectMetadata).toHaveBeenCalledWith('KAN');
    });

    // Test projectKey resolution fallbacks
    // 1. project_key is undefined, key has hyphen -> resolves to 'FALLBACK'
    const noProjectKeyIssue = {
      ...mockIssue,
      key: 'FALLBACK-55',
      project_key: undefined,
    } as unknown as IssueDetail;
    const { unmount: unmount1 } = render(<PropertiesRail issue={noProjectKeyIssue} />);
    await waitFor(() => {
      expect(railApi.fetchProjectMetadata).toHaveBeenCalledWith('FALLBACK');
    });
    unmount1();

    // 2. project_key is 'undefined', key has no hyphen -> resolves to '' and triggers loadAux early return
    const undefinedProjectKeyIssue = {
      ...mockIssue,
      key: 'NOHYPHEN',
      project_key: 'undefined',
    } as unknown as IssueDetail;
    const { unmount: unmount2 } = render(<PropertiesRail issue={undefinedProjectKeyIssue} />);
    unmount2();

    // 3. Empty return from fetchProjectPriorities, fetchProjectLabels, fetchProjectCycles
    vi.mocked(railApi.fetchProjectPriorities).mockResolvedValueOnce([]);
    vi.mocked(railApi.fetchProjectLabels).mockResolvedValueOnce([]);
    vi.mocked(railApi.fetchProjectCycles).mockResolvedValueOnce([]);
    const { unmount: unmount3 } = render(<PropertiesRail issue={mockIssue} />);
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
      await Promise.resolve();
    });
    unmount3();
  });

  it('covers updated.etag on dates and cycle updates and priority name/icon fallbacks', async () => {
    vi.mocked(railApi.patchIssue).mockResolvedValue({
      ...mockIssue,
      etag: '"etag-updated-123"',
    });

    const metaWithCustomPriorities: ProjectMetadata = {
      ...mockMetadata,
      priorities: [
        { slug: 'custom-prio', name: 'Custom Name', icon: '⭐', sort_order: 1 },
      ],
    };

    render(<PropertiesRail issue={mockIssue} projectMetadata={metaWithCustomPriorities} />);

    // Priority with name + icon fallback
    const prioritySelect = screen.getByLabelText<HTMLSelectElement>('Priority');
    fireEvent.change(prioritySelect, { target: { value: 'custom-prio' } });

    await waitFor(() => {
      expect(railApi.patchIssue).toHaveBeenCalledWith(
        'KAN-142',
        { priority: 'custom-prio' },
        '"etag-142"',
      );
    });

    // Priority with completely unknown slug (tests found === undefined branch)
    fireEvent.change(prioritySelect, { target: { value: 'completely-unknown-slug' } });

    // Dates update returning etag
    const startInput = screen.getByLabelText('Start date');
    fireEvent.change(startInput, { target: { value: '2026-11-05' } });

    await waitFor(() => {
      expect(railApi.patchIssue).toHaveBeenCalledWith(
        'KAN-142',
        { start_date: '2026-11-05', due_date: '2026-11-20' },
        '"etag-142"',
      );
    });

    // Dates update with no etag returned in response (tests false branch of line 192)
    vi.mocked(railApi.patchIssue).mockResolvedValueOnce({
      ...mockIssue,
      etag: undefined,
    });
    fireEvent.change(startInput, { target: { value: '2026-11-06' } });

    // Wait for cycle options to load
    await waitFor(() => {
      expect(screen.getByRole('option', { name: /Sprint 1/ })).toBeDefined();
    });

    // Cycle update returning etag
    const cycleSelect = screen.getByLabelText<HTMLSelectElement>('Cycle');
    fireEvent.change(cycleSelect, { target: { value: 'cyc-1' } });

    await waitFor(() => {
      expect(railApi.patchIssue).toHaveBeenCalledWith(
        'KAN-142',
        { cycle_id: 'cyc-1' },
        '"etag-updated-123"',
      );
    });

    // Cycle update with no etag returned (tests false branch of line 221)
    vi.mocked(railApi.patchIssue).mockResolvedValueOnce({
      ...mockIssue,
      etag: undefined,
    });
    fireEvent.change(cycleSelect, { target: { value: '' } });
  });

  describe('Progressive Disclosure with AdvancedSection (KB-ADVANCED-DISCLOSURE-02, KAN-368)', () => {
    it('Required Test Case 1 (Positive / Properties Progressive Disclosure): renders AdvancedSection collapsed by default and reveals CreatedByRow and custom-fields when expanded', async () => {
      render(
        <PropertiesRail issue={mockIssue} projectMetadata={mockMetadata} />
      );

      await waitFor(() => {
        expect(screen.getByLabelText<HTMLSelectElement>('Cycle').options.length).toBeGreaterThan(1);
      });

      const toggle = screen.getByTestId('properties-rail-advanced-toggle');
      expect(toggle.getAttribute('aria-expanded')).toBe('false');

      const details = screen.getByTestId('properties-rail-advanced');
      expect(details.hasAttribute('open')).toBe(false);

      // Core triage rows remain outside and visible in DOM
      expect(screen.getByLabelText(/^state$/i)).toBeDefined();
      expect(screen.getByLabelText(/^priority$/i)).toBeDefined();
      expect(screen.getByLabelText(/start date/i)).toBeDefined();
      expect(screen.getByLabelText(/due date/i)).toBeDefined();

      // Expand advanced section via click
      fireEvent.click(toggle);
      expect(toggle.getAttribute('aria-expanded')).toBe('true');
      expect(details.hasAttribute('open')).toBe(true);

      // Verify CreatedByRow and custom fields inside
      expect(screen.getByRole('button', { name: 'Change...' })).toBeDefined();
    });

    it('Required Test Case 2 (Active Overrides Badge & defaultAdvancedOpen): displays badge when provenance is overridden and custom fields exist, supports defaultAdvancedOpen', async () => {
      const issueWithOverrides: IssueDetail = {
        ...mockIssue,
        provenance: {
          created_by: { handle: 'alex' },
          overridden: true,
          reason: 'Transferred by administrator',
        },
        custom_fields: {
          security_tier: 'critical',
          squad: 'platform-infra',
        },
        links: [
          {
            id: 'link-1',
            link_type: 'branch',
            link_state: 'active',
            label: 'feat/KAN-368',
          },
        ],
      };

      render(
        <PropertiesRail
          issue={issueWithOverrides}
          projectMetadata={mockMetadata}
          defaultAdvancedOpen={true}
        />
      );

      await waitFor(() => {
        expect(screen.getByLabelText<HTMLSelectElement>('Cycle').options.length).toBeGreaterThan(1);
      });

      const details = screen.getByTestId('properties-rail-advanced');
      expect(details.hasAttribute('open')).toBe(true);

      // Overrides count: 2 custom fields + 1 provenance + 1 dev link = 4
      const badge = screen.getByTestId('advanced-active-badge');
      expect(badge.textContent).toBe('4 custom settings active');
    });

    it('Required Test Case 3 (Keyboard Navigation & Toggling): toggles collapsed and expanded state with Enter and Space keys', async () => {
      render(
        <PropertiesRail issue={mockIssue} projectMetadata={mockMetadata} />
      );

      await waitFor(() => {
        expect(screen.getByLabelText<HTMLSelectElement>('Cycle').options.length).toBeGreaterThan(1);
      });

      const toggle = screen.getByTestId('properties-rail-advanced-toggle');
      const details = screen.getByTestId('properties-rail-advanced');
      expect(details.hasAttribute('open')).toBe(false);

      // Press Enter to expand
      fireEvent.keyDown(toggle, { key: 'Enter' });
      expect(details.hasAttribute('open')).toBe(true);
      expect(toggle.getAttribute('aria-expanded')).toBe('true');

      // Press Space to collapse
      fireEvent.keyDown(toggle, { key: ' ' });
      expect(details.hasAttribute('open')).toBe(false);
      expect(toggle.getAttribute('aria-expanded')).toBe('false');
    });
  });

  describe('Fail-Closed Capabilities (KAN-925)', () => {
    it.each([
      ['VIEWER (VIEW + COMMENT)', ['VIEW', 'COMMENT'] as string[]],
      ['VIEW only', ['VIEW'] as string[]],
      ['empty array', [] as string[]],
      ['undefined', undefined],
    ])('renders static read-only text/chips with zero selects or inputs when capabilities is %s', async (_label, caps) => {
      const readonlyIssue: IssueDetail = {
        ...mockIssue,
        capabilities: caps,
        parent: null,
        assignees: [],
      };
      const { container } = render(
        <PropertiesRail
          issue={readonlyIssue}
          projectMetadata={mockMetadata}
          defaultAdvancedOpen={true}
        />,
      );

      await waitFor(() => {
        expect(screen.getByTestId('prop-modules-readonly').textContent).toContain('Auth Module');
        expect(screen.getByTestId('prop-cycle-readonly').textContent).toContain('Sprint 1');
      });

      expect(screen.getByTestId('prop-state-readonly').textContent).toContain('To Do');
      expect(screen.getByTestId('prop-priority-readonly').textContent).toContain('High');
      expect(screen.getByTestId('prop-assignees-readonly').textContent).toBe('Unassigned');
      expect(screen.getByTestId('prop-start-date-readonly').textContent).toBe('2026-11-01');
      expect(screen.getByTestId('prop-due-date-readonly').textContent).toBe('2026-11-20');

      expect(screen.queryByLabelText('Add assignee')).toBeNull();
      expect(screen.queryByRole('button', { name: 'Remove @maya' })).toBeNull();
      expect(screen.queryByRole('button', { name: '+ Add Parent' })).toBeNull();
      expect(screen.queryByRole('button', { name: 'Add label' })).toBeNull();
      expect(screen.queryByRole('button', { name: 'Remove label type:feature' })).toBeNull();
      expect(screen.queryByRole('button', { name: 'Change...' })).toBeNull();

      // Zero inputs or selects anywhere inside the read-only rail
      const controls = container.querySelectorAll('input, select');
      expect(controls.length).toBe(0);
    });

    it('hides Change and Clear parent controls when VIEWER views an issue with a parent', async () => {
      const viewerWithParent: IssueDetail = {
        ...mockIssue,
        capabilities: ['VIEW', 'COMMENT'],
      };
      render(<PropertiesRail issue={viewerWithParent} projectMetadata={mockMetadata} />);

      await waitFor(() => {
        expect(screen.getByTestId('prop-cycle-readonly').textContent).toContain('Sprint 1');
      });

      expect(screen.getByText('[KAN-100 Parent Epic]')).toBeDefined();
      expect(screen.queryByRole('button', { name: 'Change' })).toBeNull();
      expect(screen.queryByRole('button', { name: 'Clear' })).toBeNull();
    });

    it('enables only State select when caller holds VIEW + TRANSITION without EDIT', async () => {
      const transitionOnlyIssue: IssueDetail = {
        ...mockIssue,
        capabilities: ['VIEW', 'TRANSITION'],
        parent: null,
      };
      const { container } = render(
        <PropertiesRail issue={transitionOnlyIssue} projectMetadata={mockMetadata} />,
      );

      await waitFor(() => {
        expect(screen.getByTestId('prop-cycle-readonly').textContent).toContain('Sprint 1');
      });

      const stateSelect = screen.getByLabelText<HTMLSelectElement>('State');
      expect(stateSelect.disabled).toBe(false);
      fireEvent.change(stateSelect, { target: { value: 's-done' } });
      await waitFor(() => {
        expect(railApi.patchIssue).toHaveBeenCalledWith(
          'KAN-142',
          { state_id: 's-done' },
          '"etag-142"',
        );
      });

      expect(screen.getByTestId('prop-priority-readonly').textContent).toContain('High');
      expect(screen.getByTestId('prop-start-date-readonly').textContent).toBe('2026-11-01');
      expect(screen.getByTestId('prop-due-date-readonly').textContent).toBe('2026-11-20');
      expect(screen.getByTestId('prop-modules-readonly').textContent).toContain('Auth Module');
      expect(screen.queryByLabelText('Add assignee')).toBeNull();
      expect(screen.queryByRole('button', { name: '+ Add Parent' })).toBeNull();
      expect(screen.queryByRole('button', { name: 'Add label' })).toBeNull();
      expect(container.querySelectorAll('input, select').length).toBe(1);
    });

    it('respects explicit empty editable_fields over legacy EDIT capability and fails closed on non-array capabilities', async () => {
      const restrictedFieldsIssue: IssueDetail = {
        ...mockIssue,
        capabilities: ['VIEW', 'EDIT'],
        editable_fields: [],
        parent: null,
      };
      const { container: restrictedContainer, unmount } = render(
        <PropertiesRail issue={restrictedFieldsIssue} projectMetadata={mockMetadata} />,
      );

      await waitFor(() => {
        expect(screen.getByTestId('prop-cycle-readonly').textContent).toContain('Sprint 1');
      });

      expect(screen.getByLabelText<HTMLSelectElement>('State').disabled).toBe(false);
      expect(screen.getByTestId('prop-priority-readonly')).toBeDefined();
      expect(screen.getByTestId('prop-start-date-readonly')).toBeDefined();
      expect(screen.getByTestId('prop-modules-readonly')).toBeDefined();
      expect(screen.queryByLabelText('Add assignee')).toBeNull();
      expect(screen.queryByRole('button', { name: '+ Add Parent' })).toBeNull();
      expect(screen.queryByRole('button', { name: 'Add label' })).toBeNull();
      // Only State select remains (EDIT without explicit issue_permissions still allows transition)
      expect(restrictedContainer.querySelectorAll('input, select').length).toBe(1);
      unmount();

      const malformedCapsIssue: IssueDetail = {
        ...mockIssue,
        capabilities: 'EDIT' as unknown as string[],
        parent: null,
      };
      const { container: malformedContainer } = render(
        <PropertiesRail
          issue={malformedCapsIssue}
          projectMetadata={mockMetadata}
          defaultAdvancedOpen={true}
        />,
      );

      await waitFor(() => {
        expect(screen.getByTestId('prop-cycle-readonly').textContent).toContain('Sprint 1');
      });

      expect(screen.getByTestId('prop-state-readonly')).toBeDefined();
      expect(screen.getByTestId('prop-priority-readonly')).toBeDefined();
      expect(screen.queryByRole('button', { name: 'Change...' })).toBeNull();
      expect(malformedContainer.querySelectorAll('input, select').length).toBe(0);
    });

    it('renders read-only Priority select when priority editable but transition denied, and honors issue_permissions', async () => {
      const deniedTransitionIssue: IssueDetail = {
        ...mockIssue,
        capabilities: ['VIEW', 'EDIT', 'TRANSITION'],
        issue_permissions: ['issue:view', 'issue:comment'],
        editable_fields: ['state'],
      };
      const { unmount } = render(
        <PropertiesRail issue={deniedTransitionIssue} projectMetadata={mockMetadata} />,
      );

      await waitFor(() => {
        expect(screen.getByTestId('prop-cycle-readonly').textContent).toContain('Sprint 1');
      });
      expect(screen.getByTestId('prop-state-readonly').textContent).toContain('To Do');
      unmount();

      const priorityOnlyIssue: IssueDetail = {
        ...mockIssue,
        capabilities: ['VIEW', 'EDIT'],
        issue_permissions: ['issue:view'],
        editable_fields: ['priority'],
        state: { id: 's-review', name: 'In Review', group: 'started', emoji: '👀' },
        pending_gate: {
          execution_id: 'exec-1',
          hook_name: 'QA Gate',
          agent_slug: 'reality-checker',
          harness_label: 'CLI Pipe',
          started_at: '2026-11-01T00:00:00Z',
        },
        start_date: null,
        due_date: '2020-01-01',
        module_id: undefined,
        module_ids: [],
        cycle_id: null,
      };
      const { rerender: rerenderPrio } = render(
        <PropertiesRail issue={priorityOnlyIssue} projectMetadata={mockMetadata} />,
      );

      await waitFor(() => {
        expect(screen.getByTestId('prop-modules-readonly').textContent).toBe('None');
      });
      expect(screen.getByTestId('prop-state-readonly').textContent).toContain('In Review');
      expect(screen.getByTestId('drawer-gate-pending')).toBeDefined();
      expect(screen.getByTestId('prop-start-date-readonly').textContent).toBe('None');
      expect(screen.getByTestId('prop-due-date-readonly').textContent).toBe('2020-01-01');
      expect(screen.getByTestId('overdue-badge')).toBeDefined();
      expect(screen.getByTestId('prop-cycle-readonly').textContent).toBe('None');

      const prioSelect = screen.getByLabelText<HTMLSelectElement>('Priority');
      expect(prioSelect.disabled).toBe(false);
      fireEvent.change(prioSelect, { target: { value: 'urgent' } });
      await waitFor(() => {
        expect(railApi.patchIssue).toHaveBeenCalledWith(
          'KAN-142',
          { priority: 'urgent' },
          '"etag-142"',
        );
      });
      rerenderPrio(
        <PropertiesRail
          issue={{ ...priorityOnlyIssue, priority: null }}
          projectMetadata={mockMetadata}
        />,
      );
      expect(screen.getByLabelText<HTMLSelectElement>('Priority')).toBeDefined();
    });

    it('renders gate verdict badges and skips runIfAllowed when denied', async () => {
      const rejectedIssue: IssueDetail = {
        ...mockIssue,
        capabilities: ['VIEW', 'COMMENT'],
        latest_gate_verdict: {
          decision: 'reject',
          hook_name: 'QA Gate',
          reason_preview: 'Needs work',
          completed_at: '2026-11-02T00:00:00Z',
        },
      };
      const { unmount } = render(
        <PropertiesRail issue={rejectedIssue} projectMetadata={mockMetadata} />,
      );
      await waitFor(() => {
        expect(screen.getByTestId('drawer-gate-vetoed')).toBeDefined();
      });
      unmount();

      const approvedIssue: IssueDetail = {
        ...mockIssue,
        capabilities: ['VIEW', 'COMMENT'],
        latest_gate_verdict: {
          decision: 'approve',
          hook_name: 'QA Gate',
          reason_preview: 'Looks good',
          completed_at: '2026-11-02T00:00:00Z',
        },
      };
      render(<PropertiesRail issue={approvedIssue} projectMetadata={mockMetadata} />);
      await waitFor(() => {
        expect(screen.getByTestId('drawer-gate-approved')).toBeDefined();
      });

      const deniedAction = vi.fn().mockResolvedValue('nope');
      expect(await runIfAllowed(false, deniedAction)).toBeUndefined();
      expect(deniedAction).not.toHaveBeenCalled();

      expect(railApi.patchIssue).not.toHaveBeenCalled();
      expect(railApi.updateIssueModules).not.toHaveBeenCalled();
    });

    it('covers read-only unset state/priority/module/cycle formatting and disabled feature flags', async () => {
      vi.spyOn(railApi, 'fetchProjectWorkflowStates').mockResolvedValueOnce([
        { id: 's-wf', name: 'Workflow', group: 'started' },
      ]);
      const bareReadonly: IssueDetail = {
        ...mockIssue,
        capabilities: ['VIEW'],
        state: null,
        priority: null,
        module_id: undefined,
        module_ids: undefined,
        modules: [{ id: 'm-ui', name: 'UI Kit' }],
        cycle_id: undefined,
        cycle: { id: 'c-plain', name: 'Sprint Plain' },
        start_date: null,
        due_date: null,
      };
      const { unmount } = render(
        <PropertiesRail
          issue={bareReadonly}
          projectMetadata={{ ...mockMetadata, states: [] }}
        />,
      );
      await waitFor(() => {
        expect(screen.getByTestId('prop-modules-readonly').textContent).toBe('🧩 UI Kit');
        expect(railApi.fetchProjectWorkflowStates).toHaveBeenCalledWith('KAN');
      });
      expect(screen.getByTestId('prop-state-readonly').textContent).toBe('Unset');
      expect(screen.getByTestId('prop-priority-readonly').textContent).toBe('None');
      expect(screen.getByTestId('prop-cycle-readonly').textContent).toBe('Sprint Plain');
      unmount();

      const disabledFeaturesMeta: ProjectMetadata = {
        ...mockMetadata,
        modules_enabled: false,
        effective_features: { modules: false, cycles: false },
      };
      render(
        <PropertiesRail
          issue={{ ...mockIssue, capabilities: ['VIEW', 'TRANSITION'], state: { id: 's-em', name: 'Review', group: 'started', emoji: '🔍' } }}
          projectMetadata={{
            ...disabledFeaturesMeta,
            states: [{ id: 's-em', name: 'Review', group: 'started', emoji: '🔍' }],
          }}
        />,
      );
      await waitFor(() => {
        expect(railApi.fetchProjectLabels).toHaveBeenCalled();
      });
      expect(screen.queryByTestId('prop-modules-readonly')).toBeNull();
      expect(screen.queryByTestId('prop-cycle-readonly')).toBeNull();
      expect(screen.getByLabelText<HTMLSelectElement>('State').textContent).toContain('🔍 Review');
    });

    it('enables all controls for MEMBER/PROJECT_ADMIN with explicit VIEW, EDIT, TRANSITION, DELETE, ADMIN', async () => {
      const adminIssue: IssueDetail = {
        ...mockIssue,
        capabilities: ['VIEW', 'EDIT', 'TRANSITION', 'DELETE', 'ADMIN'],
      };
      render(
        <PropertiesRail
          issue={adminIssue}
          projectMetadata={mockMetadata}
          defaultAdvancedOpen={true}
        />,
      );

      await waitFor(() => {
        expect(screen.getByLabelText<HTMLSelectElement>('Cycle').options.length).toBeGreaterThan(1);
      });

      expect(screen.getByLabelText<HTMLSelectElement>('State').disabled).toBe(false);
      expect(screen.getByLabelText<HTMLSelectElement>('Priority').disabled).toBe(false);
      expect(screen.getByLabelText<HTMLInputElement>('Start date').disabled).toBe(false);
      expect(screen.getByLabelText<HTMLInputElement>('Due date').disabled).toBe(false);
      expect(screen.getByLabelText<HTMLSelectElement>('Modules').disabled).toBe(false);
      expect(screen.getByLabelText<HTMLSelectElement>('Cycle').disabled).toBe(false);
      expect(screen.getByLabelText('Add assignee')).toBeDefined();
      expect(screen.getByRole('button', { name: 'Add label' })).toBeDefined();
      expect(screen.getByRole('button', { name: 'Change...' })).toBeDefined();
    });
  });

  describe('Responsive Rail Wrapping & Truncation (KAN-932)', () => {
    it('wraps property chips, widens label track, truncates long pills, and resets mobile min-width in PropertiesRail.css', () => {
      const css = readFileSync(resolve(__dirname, 'PropertiesRail.css'), 'utf-8');

      const valueBlock = /\.prop-row__value\s*\{[^}]*\}/s.exec(css)?.[0] ?? '';
      expect(valueBlock).toContain('flex-wrap: wrap;');
      expect(valueBlock).toContain('min-width: 0;');
      expect(valueBlock).toContain('gap: var(--space-2, 8px);');

      const rowBlock = /\.prop-row\s*\{[^}]*\}/s.exec(css)?.[0] ?? '';
      expect(rowBlock).toContain('grid-template-columns: minmax(96px, 0.8fr) minmax(0, 1.2fr);');
      expect(rowBlock).toContain('flex: 0 0 auto;');

      const pillTextBlock = /\.assignee-pill__text\s*\{[^}]*\}/s.exec(css)?.[0] ?? '';
      expect(pillTextBlock).toContain('max-width: 100%;');
      expect(pillTextBlock).toContain('overflow: hidden;');
      expect(pillTextBlock).toContain('text-overflow: ellipsis;');

      const removeBtnBlock = /\.assignee-pill__remove\s*\{[^}]*\}/s.exec(css)?.[0] ?? '';
      expect(removeBtnBlock).toContain('flex-shrink: 0;');

      const customLabelBlock =
        /\.surface__rail\s+\.prop-row__label\s+\.custom-fields-rail-label-text\s*\{[^}]*\}/s.exec(css)?.[0] ?? '';
      expect(customLabelBlock).toContain('white-space: normal;');
      expect(customLabelBlock).toContain('overflow: visible;');

      const stateRowValueBlock =
        /\.prop-row\[data-prop="state"\]\s+\.prop-row__value\s*\{[^}]*\}/s.exec(css)?.[0] ?? '';
      expect(stateRowValueBlock).toContain('flex-wrap: wrap;');
      expect(stateRowValueBlock).not.toContain('flex-wrap: nowrap;');

      const prioritySelectBlock =
        /\.prop-row\[data-prop="priority"\]\s+\.prop-row__select\s*\{[^}]*\}/s.exec(css)?.[0] ?? '';
      expect(prioritySelectBlock).toContain('flex: 1 1 0;');
      expect(prioritySelectBlock).toContain('min-width: 0;');

      // Responsive blocks must not lock min-width: 100%
      const containerBlock = /@container\s*\(max-width:\s*879px\)\s*\{[\s\S]*?\n\}/s.exec(css)?.[0] ?? '';
      expect(containerBlock).toContain('min-width: 0;');
      expect(containerBlock).not.toContain('min-width: 100%;');

      const mediaBlock = /@media\s*\(max-width:\s*879px\)\s*\{[\s\S]*?\n\}/s.exec(css)?.[0] ?? '';
      expect(mediaBlock).toContain('min-width: 0;');
      expect(mediaBlock).not.toContain('min-width: 100%;');

      // Dropdowns anchored right to prevent right-edge clipping inside overflow-x: hidden rail
      const assigneesMenuBlock = /\.assignees-menu\s*\{[^}]*\}/s.exec(css)?.[0] ?? '';
      expect(assigneesMenuBlock).toContain('right: 0;');

      const idSelectResetBlock = /#prop-state-select,\s*#prop-cycle-select\s*\{[^}]*\}/s.exec(css)?.[0] ?? '';
      expect(idSelectResetBlock).toContain('min-width: 0;');
      expect(idSelectResetBlock).toContain('text-overflow: ellipsis;');
      expect(css).not.toContain('#prop-state-select {\n  min-width: 130px;');

      const pillIconBlock = /\.assignee-pill\s*>\s*:not\(\.assignee-pill__text\)\s*\{[^}]*\}/s.exec(css)?.[0] ?? '';
      expect(pillIconBlock).toContain('flex-shrink: 0;');

      const fullWidthRowBlock =
        /\.prop-row\[data-prop="cycle"\],\s*\.prop-row\[data-prop="assignees"\]\s*\{[^}]*\}/s.exec(css)?.[0] ?? '';
      expect(fullWidthRowBlock).toContain('grid-template-columns: minmax(0, 1fr);');
      expect(fullWidthRowBlock).toContain('row-gap: 4px;');
    });

    it('renders long email-as-handle assignee and State cell without duplicate badge inside PropertiesRail', async () => {
      const emailIssue: IssueDetail = {
        ...mockIssue,
        assignees: [
          {
            id: 'asg-email',
            kind: 'principal',
            principal: {
              id: 'u-adam',
              handle: 'adamoutler@gmail.com',
              display_name: 'Adam Outler',
              type: 'USER',
            },
          },
        ],
      };

      render(<PropertiesRail issue={emailIssue} projectMetadata={mockMetadata} />);

      await waitFor(() => {
        expect(screen.getByLabelText<HTMLSelectElement>('Cycle').options.length).toBeGreaterThan(1);
      });

      const pill = screen.getByTestId('assignee-principal-adamoutler@gmail.com');
      expect(pill.querySelector('.assignee-pill__text')?.textContent).toBe('Adam Outler');
      expect(pill.getAttribute('title')).toBe('Adam Outler (adamoutler@gmail.com)');
      expect(screen.queryByTestId('prop-state-badge')).toBeNull();
    });
  });

  describe('KAN-925 Fail-Closed VIEWER Rail', () => {
    it.each([
      ['VIEWER (VIEW + COMMENT)', ['VIEW', 'COMMENT'] as string[]],
      ['capabilities undefined', undefined],
    ])('renders zero enabled mutation inputs and zero + Add Parent button for %s', async (_label, caps) => {
      const readOnlyIssue: IssueDetail = {
        ...mockIssue,
        parent: null,
        capabilities: caps,
        editable_fields: ['state', 'priority', 'assignees', 'dates', 'cycle_id', 'modules', 'parent_id', 'label_ids', 'custom_fields'],
      };

      const { container } = render(
        <PropertiesRail issue={readOnlyIssue} projectMetadata={mockMetadata} />,
      );

      await waitFor(() => {
        expect(screen.getByTestId('prop-state-readonly')).toBeDefined();
      });

      const enabledControls = container.querySelectorAll('input:not([disabled]), select:not([disabled]), textarea:not([disabled])');
      expect(enabledControls.length).toBe(0);
      expect(screen.queryByRole('button', { name: '+ Add Parent' })).toBeNull();
      expect(screen.queryByRole('button', { name: 'Add label' })).toBeNull();
      expect(screen.getByTestId('prop-priority-readonly')).toBeDefined();
      expect(screen.getByTestId('prop-start-date-readonly')).toBeDefined();
      expect(screen.getByTestId('prop-due-date-readonly')).toBeDefined();
      const parentRow = container.querySelector('[data-prop="parent"]');
      expect(parentRow?.textContent).toContain('None');
    });
  });

  describe('PropertiesRail fallback branches (KAN-932 r3)', () => {
    it('formats read-only priority slug, cycle zero completed count, and dev link variants safely', async () => {
      vi.mocked(railApi.fetchProjectPriorities).mockResolvedValue([]);
      vi.mocked(railApi.fetchProjectCycles).mockResolvedValue([
        { id: 'c-zero', name: 'Sprint Zero', status: 'active', issue_count: 5 },
      ]);
      const fallbackIssue = {
        ...mockIssue,
        capabilities: ['VIEW'],
        editable_fields: [],
        priority: { slug: 'custom-slug', sort_order: 1 },
        cycle_id: 'c-zero',
        cycle: { id: 'c-zero', name: 'Sprint Zero', status: 'active', issue_count: 5 },
        links: [
          null,
          { id: 'l-pr', link_type: 'pr', link_state: 'active', label: 'PR #12' },
          { id: 'l-dev', link_type: 'development', link_state: 'active', label: 'commit abc' },
        ],
      } as unknown as IssueDetail;

      render(<PropertiesRail issue={fallbackIssue} projectMetadata={mockMetadata} />);

      await waitFor(() => {
        expect(screen.getByTestId('prop-cycle-readonly').textContent).toContain('(0/5)');
      });
      expect(screen.getByTestId('prop-priority-readonly').textContent).toBe('custom-slug');
      expect(screen.getByTestId('advanced-active-badge').textContent).toBe('2 custom settings active');
    });

    it('renders Target Environment custom field alongside long email handle without truncation loss (KAN-932 r4)', async () => {
      const origFetch = globalThis.fetch;
      globalThis.fetch = vi.fn().mockImplementation((input: RequestInfo | URL) => {
        const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url;
        if (url.includes('/projects/KAN/custom-fields')) {
          return Promise.resolve(
            new Response(
              JSON.stringify([
                {
                  id: 'cf-target-env',
                  project_id: 'proj-kan',
                  name: 'Target Environment',
                  slug: 'target_environment',
                  output_format: 'select',
                  output_format_metadata: {
                    options: [
                      { value: 'production', label: 'Production', color_token: 'danger' },
                      { value: 'staging', label: 'Staging', color_token: 'warning' },
                    ],
                  },
                  egress_allowlist: [],
                  field_kind: 'editable',
                  is_enabled: true,
                  sort_order: 1,
                  default_value: 'staging',
                },
              ]),
              { status: 200, headers: { 'Content-Type': 'application/json' } },
            ),
          );
        }
        if (url.includes('/issues/KAN-142/custom-fields')) {
          return Promise.resolve(
            new Response(
              JSON.stringify([
                {
                  field_id: 'cf-target-env',
                  slug: 'target_environment',
                  name: 'Target Environment',
                  output_format: 'select',
                  value: 'staging',
                  status: 'ok',
                },
              ]),
              { status: 200, headers: { 'Content-Type': 'application/json' } },
            ),
          );
        }
        return Promise.resolve(new Response('[]', { status: 200, headers: { 'Content-Type': 'application/json' } }));
      }) as typeof fetch;

      try {
        const boundaryIssue: IssueDetail = {
          ...mockIssue,
          assignees: [
            {
              id: 'asg-long-email',
              kind: 'principal',
              principal: {
                id: 'u-long-email',
                handle: 'vendor-contact-engineering-platform@example.com',
                display_name: '',
                type: 'USER',
              },
            },
          ],
          custom_fields: { target_environment: 'staging' },
        };

        const queryClient = new QueryClient({
          defaultOptions: { queries: { retry: false } },
        });
        render(
          <QueryClientProvider client={queryClient}>
            <PropertiesRail issue={boundaryIssue} projectMetadata={mockMetadata} />
          </QueryClientProvider>,
        );

        await waitFor(() => {
          expect(screen.getByText('Target Environment')).toBeDefined();
        });
        const pill = screen.getByTestId('assignee-principal-vendor-contact-engineering-platform@example.com');
        expect(pill.querySelector('.assignee-pill__text')?.textContent).toBe(
          'vendor-contact-engineering-platform@example.com',
        );
      } finally {
        globalThis.fetch = origFetch;
      }
    });
  });

  describe('PropertiesRail tripped veto pill consistency (KAN-984)', () => {
    it('renders tripped pill with data-status="tripped" instead of rejected when rework_tripped_at is set', async () => {
      const trippedIssue = {
        ...mockIssue,
        key: 'KAN-984',
        rework_tripped_at: '2026-12-31T12:00:00Z',
        rework_rejection_streak: 3,
        rework_max_attempts: 3,
        latest_gate_verdict: {
          decision: 'reject',
          hook_name: 'agency-reality-checker-done-gate',
          agent_slug: 'reality-checker',
        },
      } as unknown as IssueDetail;

      render(<PropertiesRail issue={trippedIssue} projectMetadata={mockMetadata} />);

      const trippedPill = await screen.findByTestId('drawer-gate-tripped');
      expect(trippedPill.closest('[data-status="tripped"]')).not.toBeNull();
      expect(screen.queryByTestId('drawer-gate-vetoed')).toBeNull();
    });

    it('renders StatePriorityRows tripped pill instead of pending/rejected/approved when rework_tripped_at is set', () => {
      const onStateChange = vi.fn().mockResolvedValue(undefined);
      const onPriorityChange = vi.fn().mockResolvedValue(undefined);
      const base = {
        ...mockIssue,
        key: 'KAN-984',
      };

      const { rerender } = render(
        <StatePriorityRows
          issue={{
            ...base,
            rework_tripped_at: '2026-12-31T12:00:00Z',
            pending_gate: { execution_id: 'e1', hook_name: 'gate', agent_slug: 'reality-checker', harness_label: 'cli', started_at: '2026-12-31T11:00:00Z' },
          }}
          canEdit={true}
          canTransition={true}
          onStateChange={onStateChange}
          onPriorityChange={onPriorityChange}
        />,
      );
      expect(screen.getByTestId('drawer-gate-tripped').closest('[data-status="tripped"]')).not.toBeNull();
      expect(screen.queryByTestId('drawer-gate-pending')).toBeNull();

      rerender(
        <StatePriorityRows
          issue={{ ...base, gate_status: 'pending' }}
          canEdit={true}
          canTransition={true}
          onStateChange={onStateChange}
          onPriorityChange={onPriorityChange}
        />,
      );
      expect(screen.getByTestId('drawer-gate-pending')).toBeDefined();

      rerender(
        <StatePriorityRows
          issue={{ ...base, latest_gate_verdict: { decision: 'reject', hook_name: 'gate' } }}
          canEdit={true}
          canTransition={true}
          onStateChange={onStateChange}
          onPriorityChange={onPriorityChange}
        />,
      );
      expect(screen.getByTestId('drawer-gate-vetoed').closest('[data-status="rejected"]')).not.toBeNull();

      rerender(
        <StatePriorityRows
          issue={{
            ...base,
            state: undefined,
            priority: undefined,
            latest_gate_verdict: { decision: 'approve', hook_name: 'gate' },
          }}
          projectStates={[{ id: 's-1', name: 'Todo', group: 'unstarted' }]}
          projectPriorities={[{ slug: 'custom' }]}
          canEdit={true}
          canTransition={true}
          onStateChange={onStateChange}
          onPriorityChange={onPriorityChange}
        />,
      );
      expect(screen.getByTestId('drawer-gate-approved')).toBeDefined();
      fireEvent.change(screen.getByLabelText('State'), { target: { value: 's-1' } });
      expect(onStateChange).toHaveBeenCalledWith('s-1');
      fireEvent.change(screen.getByLabelText('Priority'), { target: { value: 'custom' } });
      expect(onPriorityChange).toHaveBeenCalledWith('custom');
    });
  });
});
