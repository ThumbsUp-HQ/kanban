/**
 * Dedicated Edge Tests for TransitionRuleCard (KANBA-211, S8.1).
 * Directly triggers out-of-bounds keyboard reorder and drop edge paths.
 */

import React from 'react';
import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import { TransitionRuleCard } from './TransitionRuleCard';
import type { TransitionRule, WorkflowHook } from './api';

vi.mock('./HookPipelineRow', () => ({
  HookPipelineRow: (props: {
    hook: WorkflowHook;
    index: number;
    total: number;
    onMove?: (id: string, dir: 'up' | 'down') => void;
    onDropReorder?: (src: string, tgt: string) => void;
    onToggle?: (id: string, isEnabled: boolean) => void;
    onDetach?: (id: string) => void;
  }) => (
    <div data-testid={`hook-row-${props.hook.id}`}>
      <button
        data-testid={`toggle-${props.hook.id}`}
        onClick={() => props.onToggle?.(props.hook.id, !props.hook.is_enabled)}
      >
        Toggle
      </button>
      <button
        data-testid={`detach-${props.hook.id}`}
        onClick={() => props.onDetach?.(props.hook.id)}
      >
        Detach
      </button>
      <button
        data-testid={`move-up-${props.hook.id}`}
        onClick={() => props.onMove?.(props.hook.id, 'up')}
      >
        Move Up
      </button>
      <button
        data-testid={`move-down-${props.hook.id}`}
        onClick={() => props.onMove?.(props.hook.id, 'down')}
      >
        Move Down
      </button>
      <button
        data-testid={`move-nonexistent-${props.hook.id}`}
        onClick={() => props.onMove?.('non-existent-hook', 'up')}
      >
        Move Nonexistent
      </button>
      <button
        data-testid={`drop-same-${props.hook.id}`}
        onClick={() => props.onDropReorder?.(props.hook.id, props.hook.id)}
      >
        Drop Same
      </button>
      <button
        data-testid={`drop-unknown-src-${props.hook.id}`}
        onClick={() => props.onDropReorder?.('unknown-src', props.hook.id)}
      >
        Drop Unknown Source
      </button>
      <button
        data-testid={`drop-valid-${props.hook.id}`}
        onClick={() => props.onDropReorder?.('hk-1', 'hk-2')}
      >
        Drop Valid
      </button>
      <button
        data-testid={`drop-unknown-tgt-${props.hook.id}`}
        onClick={() => props.onDropReorder?.(props.hook.id, 'unknown-tgt')}
      >
        Drop Unknown Target
      </button>
    </div>
  ),
}));

describe('TransitionRuleCard Edge Reordering Branches', () => {
  const mockHooks: WorkflowHook[] = [
    {
      id: 'hk-1',
      name: 'Hook Alpha',
      from_state: 'todo',
      to_state: 'in_progress',
      hook_kind: 'sync_validator',
      harness_kind: 'in_app_sdk',
      sort_rank: '0|hzzzzz:',
      failure_policy: 'fail_closed',
      is_enabled: true,
      manifest_sha256: 'sha-1',
    },
    {
      id: 'hk-2',
      name: 'Hook Beta',
      from_state: 'todo',
      to_state: 'in_progress',
      hook_kind: 'sync_validator',
      harness_kind: 'in_app_sdk',
      sort_rank: '0|hzzzzz:',
      failure_policy: 'fail_closed',
      is_enabled: true,
      manifest_sha256: 'sha-2',
    },
  ];

  const mockRule: TransitionRule = {
    from_state: 'todo',
    to_state: 'in_progress',
    active_hook_count: 2,
    hooks: mockHooks,
  };

  it('covers all early return branches for keyboard moves and drop reordering', () => {
    const onReorder = vi.fn().mockResolvedValue(undefined);

    render(
      <TransitionRuleCard
        rule={mockRule}
        projectKey="KAN"
        onReorder={onReorder}
        onToggle={vi.fn()}
        onEdit={vi.fn()}
        onDetach={vi.fn()}
        onAddHook={vi.fn()}
        onDryRun={vi.fn()}
      />,
    );

    // 1. Move up from index 0 -> targetIndex (-1) < 0
    fireEvent.click(screen.getByTestId('move-up-hk-1'));

    // 2. Move down from last index -> targetIndex (2) >= length (2)
    fireEvent.click(screen.getByTestId('move-down-hk-2'));

    // 3. Move nonexistent hook -> currentIndex === -1
    fireEvent.click(screen.getByTestId('move-nonexistent-hk-1'));

    // 4. Drop same hook -> sourceIndex === targetIndex
    fireEvent.click(screen.getByTestId('drop-same-hk-1'));

    // 5. Drop with unknown source -> sourceIndex === -1
    fireEvent.click(screen.getByTestId('drop-unknown-src-hk-1'));

    // 6. Drop with unknown target -> targetIndex === -1
    fireEvent.click(screen.getByTestId('drop-unknown-tgt-hk-1'));

    // None of these should call onReorder because all returned early
    expect(onReorder).not.toHaveBeenCalled();
  });

  it('covers keyboard move and drop reorder failure branches with Error and non-Error', async () => {
    // 1. Keyboard move throws Error
    const onReorderError = vi.fn().mockRejectedValue(new Error('Network error'));
    const { unmount } = render(
      <TransitionRuleCard
        rule={mockRule}
        projectKey="KAN"
        onReorder={onReorderError}
        onToggle={vi.fn()}
        onEdit={vi.fn()}
        onDetach={vi.fn()}
        onAddHook={vi.fn()}
        onDryRun={vi.fn()}
      />,
    );

    fireEvent.click(screen.getByTestId('move-down-hk-1'));
    expect(await screen.findByText('Network error')).toBeDefined();
    unmount();

    // 2. Keyboard move throws non-Error
    const onReorderNonError = vi.fn().mockRejectedValue('reorder-string-error');
    const { unmount: unmount2 } = render(
      <TransitionRuleCard
        rule={mockRule}
        projectKey="KAN"
        onReorder={onReorderNonError}
        onToggle={vi.fn()}
        onEdit={vi.fn()}
        onDetach={vi.fn()}
        onAddHook={vi.fn()}
        onDryRun={vi.fn()}
      />,
    );

    fireEvent.click(screen.getByTestId('move-down-hk-1'));
    expect(await screen.findByText('Reorder failed: 422 REORDER_SET_MISMATCH')).toBeDefined();
    unmount2();

    // 3. Drop reorder throws Error
    const onDropError = vi.fn().mockRejectedValue(new Error('Drop network error'));
    const { unmount: unmount3 } = render(
      <TransitionRuleCard
        rule={mockRule}
        projectKey="KAN"
        onReorder={onDropError}
        onToggle={vi.fn()}
        onEdit={vi.fn()}
        onDetach={vi.fn()}
        onAddHook={vi.fn()}
        onDryRun={vi.fn()}
      />,
    );

    fireEvent.click(screen.getByTestId('drop-valid-hk-1'));
    expect(await screen.findByText('Drop network error')).toBeDefined();
    unmount3();

    // 4. Drop reorder throws non-Error
    const onDropNonError = vi.fn().mockRejectedValue('drop-string-error');
    render(
      <TransitionRuleCard
        rule={mockRule}
        projectKey="KAN"
        onReorder={onDropNonError}
        onToggle={vi.fn()}
        onEdit={vi.fn()}
        onDetach={vi.fn()}
        onAddHook={vi.fn()}
        onDryRun={vi.fn()}
      />,
    );

    fireEvent.click(screen.getByTestId('drop-valid-hk-1'));
    expect(await screen.findByText('Reorder failed: 422 REORDER_SET_MISMATCH')).toBeDefined();
  });

  it('renders semantic flex connector line, SVG chevron, and accessible pill badge instead of ASCII art (KAN-944)', () => {
    const { container } = render(
      <TransitionRuleCard
        rule={{ ...mockRule, hooks: mockHooks.slice(0, 1) }}
        projectKey="KAN"
        onReorder={vi.fn()}
        onToggle={vi.fn()}
        onEdit={vi.fn()}
        onDetach={vi.fn()}
        onAddHook={vi.fn()}
        onDryRun={vi.fn()}
      />,
    );

    const connector = container.querySelector('.transition-arrow-connector');
    expect(connector).not.toBeNull();
    expect(connector?.getAttribute('role')).toBe('group');
    expect(connector?.getAttribute('aria-label')).toBe(
      'Transition from todo to in_progress with 1 active hook',
    );
    expect(container.textContent).not.toContain('========(');
    expect(container.textContent).not.toContain(')========>');
    expect(container.querySelectorAll('.transition-arrow-line')).toHaveLength(2);
    expect(container.querySelector('svg.transition-arrow-chevron')).not.toBeNull();
    const badge = screen.getByTestId('active-hooks-count');
    expect(badge.textContent).toBe('1 Active Hook');
    expect(badge.getAttribute('aria-label')).toBe('1 active hook');
  });

  it('covers add hook, dry-run, toggle, detach, empty hooks, and Review/Done/any-state labels (KAN-944)', () => {
    const onAddHook = vi.fn();
    const onDryRun = vi.fn();
    const onToggle = vi.fn().mockResolvedValue(undefined);
    const onDetach = vi.fn().mockResolvedValue(undefined);

    const { rerender } = render(
      <TransitionRuleCard
        rule={{
          from_state: 'Review',
          to_state: 'Done',
          active_hook_count: 1,
          hooks: mockHooks.map((h, i) => (i === 1 ? { ...h, is_enabled: false } : h)),
        }}
        projectKey="KAN"
        onReorder={vi.fn()}
        onToggle={onToggle}
        onEdit={vi.fn()}
        onDetach={onDetach}
        onAddHook={onAddHook}
        onDryRun={onDryRun}
      />,
    );

    fireEvent.click(screen.getByRole('button', { name: /Add hook to/i }));
    expect(onAddHook).toHaveBeenCalledWith({ from_state: 'Review', to_state: 'Done' });

    fireEvent.click(screen.getByRole('button', { name: /Dry-run against sample ticket/i }));
    expect(onDryRun).toHaveBeenCalledWith({ from_state: 'Review', to_state: 'Done' });

    fireEvent.click(screen.getByTestId('toggle-hk-1'));
    expect(onToggle).toHaveBeenCalledWith('hk-1', false);

    fireEvent.click(screen.getByTestId('detach-hk-1'));
    expect(onDetach).toHaveBeenCalledWith('hk-1');

    rerender(
      <TransitionRuleCard
        rule={{
          from_state: null,
          to_state: 'Done',
          active_hook_count: 0,
          hooks: [],
        }}
        projectKey="KAN"
        onReorder={vi.fn()}
        onToggle={onToggle}
        onEdit={vi.fn()}
        onDetach={onDetach}
        onAddHook={onAddHook}
        onDryRun={onDryRun}
      />,
    );
    expect(screen.getByTestId('empty-hooks-cta')).toBeDefined();
    expect(screen.getByTestId('active-hooks-count').textContent).toBe('0 Active Hooks');
  });
});
