import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { apiClient } from '../../api/client.ts';
import {
  draggable,
  dropTargetForElements,
} from '@atlaskit/pragmatic-drag-and-drop/element/adapter';
import { BoardCard, getCardDragData, getCardDropData } from './BoardCard.tsx';
import type { BoardAssignee, BoardIssue, BoardPriority } from './boardApi.ts';

function fireAnimationEnd(el: Element, animationName: string, eventType: 'animationend' | 'webkitAnimationEnd' = 'animationend'): void {
  const ev = Object.assign(new Event(eventType, { bubbles: true }), {
    animationName,
  });
  fireEvent(el, ev);
}

const baseIssue: BoardIssue = {
  id: 'iss-1',
  key: 'KAN-142',
  summary: 'Implement Pragmatic DnD Kanban board',
  state_id: 'state-started',
  board_rank: '0000000000000001',
  priority: { id: 'p1', label: 'Urgent', slug: 'urgent' },
  assignees: [
    { id: 'u1', handle: 'alice' },
    { id: 'u2', is_agent: true, name: 'SecurityAuditor' },
    { id: 'u3', free_text: 'SecAudit Partner' },
  ],
  due_date: '2020-01-01', // in the past
  cycle: { id: 'c1', name: 'Sprint 42' },
  gate_status: 'pending',
  has_explicit_acl: true,
};

describe('BoardCard Component', () => {
  it('renders card anatomy matching wireframe', () => {
    const { unmount } = render(<BoardCard issue={baseIssue} stateGroup="started" />);

    expect(screen.getByTestId('board-card-KAN-142')).toBeDefined();
    expect(screen.getByText('KAN-142')).toBeDefined();
    expect(screen.getByText('Implement Pragmatic DnD Kanban board')).toBeDefined();
    expect(screen.getByText('@alice')).toBeDefined();
    expect(screen.getByText('SecurityAuditor')).toBeDefined();
    expect(screen.getByText('SecAudit Partner')).toBeDefined();
    expect(screen.getByText('🔄 Sprint 42')).toBeDefined();
    expect(screen.getByTestId('gate-pending-KAN-142')).toBeDefined();
    expect(screen.getByTestId('acl-badge-KAN-142')).toBeDefined();

    unmount();
  });

  it('suppresses overdue styling when state is completed or cancelled (S7.2 8e)', () => {
    const { rerender } = render(<BoardCard issue={baseIssue} stateGroup="started" />);
    const dueDatePill = screen.getByTestId('due-date-KAN-142');
    expect(dueDatePill.className).toContain('board-card-chip--due-overdue');

    rerender(<BoardCard issue={baseIssue} stateGroup="completed" />);
    expect(screen.getByTestId('due-date-KAN-142').className).not.toContain('board-card-chip--due-overdue');

    rerender(<BoardCard issue={baseIssue} stateGroup="cancelled" />);
    expect(screen.getByTestId('due-date-KAN-142').className).not.toContain('board-card-chip--due-overdue');
  });

  it('renders XSS payloads as literal text with zero injected img/svg nodes (DoD Case 5)', () => {
    const maliciousIssue: BoardIssue = {
      id: 'iss-malicious',
      key: 'SEC-01',
      summary: '<img src=x onerror=alert(1)>',
      state_id: 'state-started',
      board_rank: '0000000000000002',
      assignees: [{ id: 'ext-1', free_text: '<svg onload=alert(1)>' }],
    };

    const { container } = render(<BoardCard issue={maliciousIssue} stateGroup="started" />);

    expect(container.querySelectorAll('img').length).toBe(0);
    expect(container.querySelectorAll('svg').length).toBe(0);

    expect(screen.getByText('<img src=x onerror=alert(1)>')).toBeDefined();
    expect(screen.getByText('<svg onload=alert(1)>')).toBeDefined();
  });

  it('handles keyboard navigation: Enter opens peek, Alt+Arrows trigger keyboard moves', () => {
    const onOpenPeek = vi.fn();
    const onKeyboardMove = vi.fn();

    render(
      <BoardCard
        issue={baseIssue}
        stateGroup="started"
        onOpenPeek={onOpenPeek}
        onKeyboardMove={onKeyboardMove}
      />,
    );

    const card = screen.getByTestId('board-card-KAN-142');
    const stateBtn = screen.getByTestId('board-card-state-btn-KAN-142');

    // Enter on child button does not trigger card open peek
    fireEvent.keyDown(stateBtn, { key: 'Enter' });
    expect(onOpenPeek).not.toHaveBeenCalled();

    fireEvent.keyDown(card, { key: 'Enter' });
    expect(onOpenPeek).toHaveBeenCalledWith('KAN-142');

    fireEvent.keyDown(card, { key: 'ArrowRight', altKey: true });
    expect(onKeyboardMove).toHaveBeenCalledWith(baseIssue, 'right');

    fireEvent.keyDown(card, { key: 'ArrowLeft', altKey: true });
    expect(onKeyboardMove).toHaveBeenCalledWith(baseIssue, 'left');

    fireEvent.keyDown(card, { key: 'ArrowUp', altKey: true });
    expect(onKeyboardMove).toHaveBeenCalledWith(baseIssue, 'up');

    fireEvent.keyDown(card, { key: 'ArrowDown', altKey: true });
    expect(onKeyboardMove).toHaveBeenCalledWith(baseIssue, 'down');
  });

  it('falls back to URL history pushState when onOpenPeek is not provided', () => {
    const pushStateSpy = vi.spyOn(window.history, 'pushState');
    render(<BoardCard issue={baseIssue} stateGroup="started" />);

    const keyLink = screen.getByTestId('board-card-key-KAN-142');
    fireEvent.click(keyLink);
    expect(pushStateSpy).toHaveBeenCalled();

    const card = screen.getByTestId('board-card-KAN-142');
    fireEvent.keyDown(card, { key: 'Enter' });
    expect(pushStateSpy).toHaveBeenCalled();
  });

  it('opens peek drawer when clicking on the card container', () => {
    const onOpenPeek = vi.fn();
    render(
      <BoardCard
        issue={baseIssue}
        stateGroup="started"
        onOpenPeek={onOpenPeek}
      />,
    );

    const card = screen.getByTestId('board-card-KAN-142');
    fireEvent.click(card);
    expect(onOpenPeek).toHaveBeenCalledWith('KAN-142');
  });

  it('renders different gate statuses, priority variants, dragging and drop edge', () => {
    const rejectedIssue: BoardIssue = {
      ...baseIssue,
      key: 'KAN-REJ',
      gate_status: 'rejected',
      priority: { id: 'p-low', label: 'Low', slug: 'low' },
      due_date: 'invalid-date',
    };
    const { rerender } = render(
      <BoardCard
        issue={rejectedIssue}
        stateGroup="started"
        isDragging={true}
        dropEdge="top"
      />,
    );
    expect(screen.getByTestId('gate-vetoed-KAN-REJ')).toBeDefined();
    expect(screen.getByTestId('board-card-KAN-REJ').getAttribute('data-dragging')).toBe('true');
    expect(screen.getByTestId('board-card-KAN-REJ').getAttribute('data-drop-target')).toBe('top');

    const approvedIssue: BoardIssue = {
      ...baseIssue,
      key: 'KAN-APP',
      gate_status: 'approved',
      priority: { id: 'p-high', label: 'High', slug: 'high' },
    };
    rerender(<BoardCard issue={approvedIssue} stateGroup="started" dropEdge="bottom" />);
    expect(screen.getByTestId('gate-approved-KAN-APP')).toBeDefined();
    expect(screen.getByTestId('board-card-KAN-APP').getAttribute('data-drop-target')).toBe('bottom');

    const medIssue: BoardIssue = {
      ...baseIssue,
      key: 'KAN-MED',
      priority: { id: 'p-med', label: 'Medium', slug: 'medium' },
    };
    rerender(<BoardCard issue={medIssue} stateGroup="started" />);
    expect(screen.getByTestId('priority-KAN-MED')).toBeDefined();
  });

  it('invokes draggable and dropTarget factories to exercise registration closures', () => {
    let capturedDragData: ReturnType<typeof getCardDragData> | undefined = undefined;
    let capturedDropData: ReturnType<typeof getCardDropData> | undefined = undefined;

    const mockDraggable: typeof draggable = (opts) => {
      if (opts.getInitialData) {
        capturedDragData = opts.getInitialData({
          element: document.createElement('div'),
          dragHandle: null,
          input: { clientY: 500 } as never,
        }) as ReturnType<typeof getCardDragData>;
      }
      return () => {
        /* no-op */
      };
    };

    const mockDropTarget: typeof dropTargetForElements = (opts) => {
      const fn = opts.getData;
      if (fn) {
        capturedDropData = fn({
          input: { clientY: 500 } as never,
          element: document.createElement('div'),
          source: {} as never,
        }) as ReturnType<typeof getCardDropData>;
      }
      return () => {
        /* no-op */
      };
    };

    render(
      <BoardCard
        issue={baseIssue}
        stateGroup="started"
        draggableFactory={mockDraggable}
        dropTargetFactory={mockDropTarget}
      />,
    );

    expect((capturedDragData as ReturnType<typeof getCardDragData> | undefined)?.issueKey).toBe('KAN-142');
    expect((capturedDropData as ReturnType<typeof getCardDropData> | undefined)?.issueKey).toBe('KAN-142');
    expect((capturedDropData as ReturnType<typeof getCardDropData> | undefined)?.edge).toBe('bottom');
  });

  it('getCardDropData and getCardDragData compute expected descriptors', () => {
    const dragData = getCardDragData(baseIssue);
    expect(dragData.issueKey).toBe('KAN-142');
    expect(dragData.type).toBe('card');

    const mockEl = {
      getBoundingClientRect: () => ({ top: 100, height: 100 } as DOMRect),
    } as HTMLElement;

    const topData = getCardDropData(mockEl, 120, baseIssue);
    expect(topData.edge).toBe('top');

    const bottomData = getCardDropData(mockEl, 160, baseIssue);
    expect(bottomData.edge).toBe('bottom');
  });

  it('covers keyboard navigation edge cases and assignee chip fallbacks', () => {
    // Missing onKeyboardMove with altKey
    const { rerender } = render(<BoardCard issue={baseIssue} stateGroup="started" />);
    const card = screen.getByTestId('board-card-KAN-142');
    fireEvent.keyDown(card, { key: 'ArrowRight', altKey: true });
    fireEvent.keyDown(card, { key: 'Escape', altKey: true });
    fireEvent.keyDown(card, { key: 'Tab' });

    // With onKeyboardMove but non-arrow key with altKey
    const onMove = vi.fn();
    rerender(<BoardCard issue={baseIssue} stateGroup="started" onKeyboardMove={onMove} />);
    fireEvent.keyDown(card, { key: 'Escape', altKey: true });
    expect(onMove).not.toHaveBeenCalled();

    // Assignees with empty id and fallbacks
    const fallbackIssue: BoardIssue = {
      ...baseIssue,
      key: 'KAN-FALLBACK',
      priority: { id: 'p-noslug', label: 'Urgent' } as unknown as BoardPriority, // label only, no slug
      assignees: [
        { id: '', is_agent: true }, // no name, no handle -> 'Agent'
        { id: '', display_name: 'Bob Ross' }, // no handle -> 'Bob Ross'
        { id: '', name: 'Charlie' }, // no handle, no display_name -> 'Charlie'
        { id: '' }, // no handle, display_name, or name -> 'user'
      ],
    };
    rerender(<BoardCard issue={fallbackIssue} stateGroup="started" />);
    expect(screen.getByText('@Bob Ross')).toBeDefined();
    expect(screen.getByText('@Charlie')).toBeDefined();
    expect(screen.getByText('@user')).toBeDefined();

    // Priority with slug only (no label) falls back to 'Priority'
    const slugOnlyIssue: BoardIssue = {
      ...baseIssue,
      key: 'KAN-SLUGONLY',
      priority: { id: 'p-nolabel', slug: 'urgent' } as unknown as BoardPriority,
    };
    rerender(<BoardCard issue={slugOnlyIssue} stateGroup="started" />);
    expect(screen.getByTestId('priority-KAN-SLUGONLY')).toBeDefined();
  });

  it('renders semantic <a href> anchors and supports peek left-click vs new-tab modifier clicks (KANBA-227)', () => {
    const onOpenPeek = vi.fn();
    render(
      <BoardCard
        issue={baseIssue}
        stateGroup="started"
        workspaceSlug="acme"
        projectKey="KAN"
        onOpenPeek={onOpenPeek}
      />,
    );

    const keyLink = screen.getByTestId('board-card-key-KAN-142');
    const summaryLink = screen.getByTestId('board-card-summary-KAN-142');

    // 1. Anchors point to canonical issue route
    expect(keyLink.getAttribute('href')).toBe('/w/acme/p/KAN/issues/KAN-142');
    expect(summaryLink.getAttribute('href')).toBe('/w/acme/p/KAN/issues/KAN-142');

    // 2. Standard left-click (button 0 without modifiers) calls preventDefault and opens peek drawer
    const leftClickEv = new MouseEvent('click', { bubbles: true, cancelable: true, button: 0 });
    const preventDefaultSpy = vi.spyOn(leftClickEv, 'preventDefault');
    act(() => {
      keyLink.dispatchEvent(leftClickEv);
    });
    expect(preventDefaultSpy).toHaveBeenCalled();
    expect(onOpenPeek).toHaveBeenCalledWith('KAN-142');

    onOpenPeek.mockClear();

    // 3. Modifier click (Ctrl+click) does NOT call preventDefault, allowing native new tab navigation
    const ctrlClickEv = new MouseEvent('click', {
      bubbles: true,
      cancelable: true,
      button: 0,
      ctrlKey: true,
    });
    const ctrlPreventSpy = vi.spyOn(ctrlClickEv, 'preventDefault');
    keyLink.dispatchEvent(ctrlClickEv);
    expect(ctrlPreventSpy).not.toHaveBeenCalled();
    expect(onOpenPeek).not.toHaveBeenCalled();

    // 4. Middle-click (button 1) does NOT call preventDefault
    const middleClickEv = new MouseEvent('click', {
      bubbles: true,
      cancelable: true,
      button: 1,
    });
    const middlePreventSpy = vi.spyOn(middleClickEv, 'preventDefault');
    summaryLink.dispatchEvent(middleClickEv);
    expect(middlePreventSpy).not.toHaveBeenCalled();
    expect(onOpenPeek).not.toHaveBeenCalled();
  });

  it('navigates via window.history when onOpenPeek is omitted', () => {
    const pushStateSpy = vi.spyOn(window.history, 'pushState');
    window.history.pushState({}, '', '/w/test-workspace/p/KAN/board');
    render(<BoardCard issue={{ ...baseIssue, key: '' }} stateGroup="started" />);

    // Click card container directly (tests targetEl fallback to cardRef)
    const cardEl = screen.getByTestId('board-card-');
    fireEvent.click(cardEl);
    expect(pushStateSpy).toHaveBeenCalled();

    // Modifier clicks with shiftKey and altKey and metaKey
    const keyLink = screen.getByTestId('board-card-key-');
    const preventNav = (e: MouseEvent) => { e.preventDefault(); };
    keyLink.addEventListener('click', preventNav);
    const shiftClick = new MouseEvent('click', { bubbles: true, cancelable: true, button: 0, shiftKey: true });
    const altClick = new MouseEvent('click', { bubbles: true, cancelable: true, button: 0, altKey: true });
    const metaClick = new MouseEvent('click', { bubbles: true, cancelable: true, button: 0, metaKey: true });
    keyLink.dispatchEvent(shiftClick);
    keyLink.dispatchEvent(altClick);
    keyLink.dispatchEvent(metaClick);
    keyLink.removeEventListener('click', preventNav);
  });

  describe('Touch & Mobile State Transition Button (KAN-44)', () => {
    it('renders state move button, opens QuickFieldPopover on click with stopPropagation, and triggers onStateTransition', () => {
      const onOpenPeek = vi.fn();
      const onStateTransition = vi.fn();
      const projectStates = [
        { id: 'st-todo', name: 'Todo', group: 'unstarted' as const, sort_order: 1 },
        { id: 'st-progress', name: 'In Progress', group: 'started' as const, sort_order: 2 },
        { id: 'st-done', name: 'Done', group: 'completed' as const, sort_order: 3 },
      ];

      const { rerender } = render(
        <BoardCard
          issue={baseIssue}
          stateGroup="started"
          onOpenPeek={onOpenPeek}
          onStateTransition={onStateTransition}
          projectStates={projectStates}
          currentUserCapabilities={['TRANSITION']}
        />,
      );

      const stateBtn = screen.getByTestId('board-card-state-btn-KAN-142');
      expect(stateBtn).toBeDefined();

      // Clicking state button opens popover and does NOT open peek
      fireEvent.click(stateBtn);
      expect(onOpenPeek).not.toHaveBeenCalled();

      // QuickFieldPopover is open
      const popover = screen.getByRole('dialog', { name: 'Quick State Picker' });
      expect(popover).toBeDefined();

      // Select 'Done' state option
      const doneOption = screen.getByRole('option', { name: 'Done' });
      fireEvent.click(doneOption);

      expect(onStateTransition).toHaveBeenCalledWith('KAN-142', 'st-done');
      expect(screen.queryByRole('dialog', { name: 'Quick State Picker' })).toBeNull();

      // Test popover onClose by opening and clicking backdrop
      fireEvent.click(stateBtn);
      const backdrop = screen.getByTestId('quick-field-backdrop');
      fireEvent.click(backdrop);
      expect(screen.queryByRole('dialog', { name: 'Quick State Picker' })).toBeNull();

      // Read-only user lacking transition capability does not render state button
      rerender(
        <BoardCard
          issue={baseIssue}
          stateGroup="started"
          currentUserCapabilities={['VIEWER']}
        />,
      );
      expect(screen.queryByTestId('board-card-state-btn-KAN-142')).toBeNull();
    });

    it('exercises canDrag callback when gate_status is pending', () => {
      let canDragFn: ((...args: unknown[]) => boolean) | undefined;
      const mockDraggable: typeof draggable = (opts) => {
        canDragFn = opts.canDrag as ((...args: unknown[]) => boolean) | undefined;
        return () => {
          /* cleanup */
        };
      };

      render(
        <BoardCard
          issue={{ ...baseIssue, gate_status: 'pending' }}
          stateGroup="started"
          draggableFactory={mockDraggable}
        />,
      );

      expect(canDragFn?.()).toBe(false);
    });
  });

  describe('Card Flip Animation & Active Highlight (KAN-572)', () => {
    it('triggers immediate onOpenPeek and board-card--flipping on card click, anchor click, and Enter, then clears on animationEnd', () => {
      const onOpenPeek = vi.fn();
      render(
        <BoardCard
          issue={baseIssue}
          stateGroup="started"
          onOpenPeek={onOpenPeek}
        />,
      );

      const card = screen.getByTestId('board-card-KAN-142');
      const keyLink = screen.getByTestId('board-card-key-KAN-142');
      const summaryLink = screen.getByTestId('board-card-summary-KAN-142');

      expect(card.className).not.toContain('board-card--flipping');
      expect(card.getAttribute('aria-expanded')).toBe('false');
      expect(card.getAttribute('data-flip-direction')).toBeNull();

      // 1. Card body click
      fireEvent.click(card);
      expect(onOpenPeek).toHaveBeenCalledTimes(1);
      expect(onOpenPeek).toHaveBeenCalledWith('KAN-142');
      expect(card.className).toContain('board-card--flipping-forward');
      expect(card.getAttribute('data-flip-direction')).toBe('forward');

      // Child animationEnd bubbling does NOT clear flipping prematurely
      fireAnimationEnd(summaryLink, 'kb-board-card-flip-y');
      expect(card.className).toContain('board-card--flipping-forward');

      // Non-flip animationEnd (e.g. arrival or unrelated) does NOT clear flipping
      fireAnimationEnd(card, 'kb-card-arrive');
      expect(card.className).toContain('board-card--flipping-forward');

      // Self flip animationEnd clears flipping
      fireAnimationEnd(card, 'kb-board-card-flip-y');
      expect(card.className).not.toContain('board-card--flipping');
      expect(card.getAttribute('data-flip-direction')).toBeNull();

      // 2. Anchor click (key & summary)
      onOpenPeek.mockClear();
      fireEvent.click(keyLink);
      expect(onOpenPeek).toHaveBeenCalledTimes(1);
      expect(card.className).toContain('board-card--flipping-forward');
      fireAnimationEnd(card, 'kb-board-card-flip-y');
      expect(card.className).not.toContain('board-card--flipping');

      onOpenPeek.mockClear();
      fireEvent.click(summaryLink);
      expect(onOpenPeek).toHaveBeenCalledTimes(1);
      expect(card.className).toContain('board-card--flipping-forward');
      fireAnimationEnd(card, 'kb-board-card-flip-y');
      expect(card.className).not.toContain('board-card--flipping');

      // 3. Enter and Space keydown
      onOpenPeek.mockClear();
      fireEvent.keyDown(card, { key: 'Enter' });
      expect(onOpenPeek).toHaveBeenCalledTimes(1);
      expect(card.className).toContain('board-card--flipping-forward');
      fireAnimationEnd(card, 'kb-board-card-flip-y');
      expect(card.className).not.toContain('board-card--flipping');

      onOpenPeek.mockClear();
      fireEvent.keyDown(card, { key: ' ' });
      expect(onOpenPeek).toHaveBeenCalledTimes(1);
      expect(onOpenPeek).toHaveBeenCalledWith('KAN-142');
      expect(card.className).toContain('board-card--flipping-forward');
      fireAnimationEnd(card, 'kb-board-card-flip-y');
      expect(card.className).not.toContain('board-card--flipping');
    });

    it('reverse-flips and calls onOpenPeek(null) on active card click, anchor click, Enter, and Space while keeping focus (KAN-581)', () => {
      const onOpenPeek = vi.fn();
      render(
        <BoardCard
          issue={baseIssue}
          stateGroup="started"
          isActive={true}
          onOpenPeek={onOpenPeek}
        />,
      );

      const card = screen.getByTestId('board-card-KAN-142');
      const keyLink = screen.getByTestId('board-card-key-KAN-142');
      const summaryLink = screen.getByTestId('board-card-summary-KAN-142');

      expect(card.getAttribute('aria-expanded')).toBe('true');

      // 1. Active card body click
      fireEvent.click(card);
      expect(onOpenPeek).toHaveBeenCalledTimes(1);
      expect(onOpenPeek).toHaveBeenCalledWith(null);
      expect(card.className).toContain('board-card--flipping-reverse');
      expect(card.getAttribute('data-flip-direction')).toBe('reverse');
      expect(document.activeElement).toBe(card);
      fireAnimationEnd(card, 'kb-board-card-flip-y-reverse');
      expect(card.className).not.toContain('board-card--flipping-reverse');
      expect(card.getAttribute('data-flip-direction')).toBeNull();

      // 2. Active card anchor click (key & summary)
      onOpenPeek.mockClear();
      fireEvent.click(keyLink);
      expect(onOpenPeek).toHaveBeenCalledWith(null);
      expect(card.className).toContain('board-card--flipping-reverse');
      expect(document.activeElement).toBe(card);
      fireAnimationEnd(card, 'kb-board-card-flip-y-reverse');

      onOpenPeek.mockClear();
      fireEvent.click(summaryLink);
      expect(onOpenPeek).toHaveBeenCalledWith(null);
      expect(card.className).toContain('board-card--flipping-reverse');
      expect(document.activeElement).toBe(card);
      fireAnimationEnd(card, 'kb-board-card-flip-y-reverse');

      // 3. Active card Enter and Space keydown
      onOpenPeek.mockClear();
      fireEvent.keyDown(card, { key: 'Enter' });
      expect(onOpenPeek).toHaveBeenCalledWith(null);
      expect(card.className).toContain('board-card--flipping-reverse');
      fireAnimationEnd(card, 'kb-board-card-flip-y-reverse');

      onOpenPeek.mockClear();
      fireEvent.keyDown(card, { key: ' ' });
      expect(onOpenPeek).toHaveBeenCalledWith(null);
      expect(card.className).toContain('board-card--flipping-reverse');
      fireAnimationEnd(card, 'kb-board-card-flip-y-reverse');
    });

    it('clears peek URL with suppressAutoPeek when active card is clicked without onOpenPeek (KAN-581)', () => {
      const pushStateSpy = vi.spyOn(window.history, 'pushState');
      window.history.replaceState({}, '', '/projects/KAN/issues?layout=board&peek=KAN-142');

      render(<BoardCard issue={baseIssue} stateGroup="started" isActive={true} />);
      const card = screen.getByTestId('board-card-KAN-142');
      fireEvent.click(card);

      expect(pushStateSpy).toHaveBeenCalledWith(
        { suppressAutoPeek: true },
        '',
        expect.not.stringContaining('peek='),
      );
      pushStateSpy.mockRestore();
    });

    it('suppresses flip animation when isDragging is true or prefers-reduced-motion is reduce', () => {
      const onOpenPeek = vi.fn();
      const origMatchMediaDesc = Object.getOwnPropertyDescriptor(window, 'matchMedia');

      try {
        // 1. Dragging guard
        const { rerender } = render(
          <BoardCard
            issue={baseIssue}
            stateGroup="started"
            isDragging={true}
            onOpenPeek={onOpenPeek}
          />,
        );
        const card = screen.getByTestId('board-card-KAN-142');
        fireEvent.click(card);
        expect(onOpenPeek).toHaveBeenCalledWith('KAN-142');
        expect(card.className).not.toContain('board-card--flipping');

        // 2. Reduced motion guard
        Object.defineProperty(window, 'matchMedia', {
          configurable: true,
          writable: true,
          value: vi.fn().mockImplementation((query: string) => ({
            matches: query === '(prefers-reduced-motion: reduce)',
            media: query,
            onchange: null,
            addListener: vi.fn(),
            removeListener: vi.fn(),
            addEventListener: vi.fn(),
            removeEventListener: vi.fn(),
            dispatchEvent: vi.fn(),
          })),
        });

        onOpenPeek.mockClear();
        rerender(
          <BoardCard
            issue={baseIssue}
            stateGroup="started"
            isDragging={false}
            onOpenPeek={onOpenPeek}
          />,
        );
        fireEvent.keyDown(card, { key: 'Enter' });
        expect(onOpenPeek).toHaveBeenCalledWith('KAN-142');
        expect(card.className).not.toContain('board-card--flipping');
      } finally {
        if (origMatchMediaDesc) {
          Object.defineProperty(window, 'matchMedia', origMatchMediaDesc);
        } else {
          Reflect.deleteProperty(window, 'matchMedia');
        }
      }
    });

    it('applies board-card--active, data-active="true", and aria-current="true" only when isActive is true', () => {
      const { rerender } = render(
        <BoardCard
          issue={baseIssue}
          stateGroup="started"
        />,
      );

      const card = screen.getByTestId('board-card-KAN-142');
      expect(card.className).not.toContain('board-card--active');
      expect(card.getAttribute('data-active')).toBeNull();
      expect(card.getAttribute('aria-current')).toBeNull();

      rerender(
        <BoardCard
          issue={baseIssue}
          stateGroup="started"
          isActive={true}
        />,
      );
      expect(card.className).toContain('board-card--active');
      expect(card.getAttribute('data-active')).toBe('true');
      expect(card.getAttribute('aria-current')).toBe('true');

      rerender(
        <BoardCard
          issue={baseIssue}
          stateGroup="started"
          isActive={false}
        />,
      );
      expect(card.className).not.toContain('board-card--active');
      expect(card.getAttribute('data-active')).toBeNull();
      expect(card.getAttribute('aria-current')).toBeNull();
    });
  });

  describe('Live Activity Sweep, Micro-Pill & Arrival Guard (KAN-920)', () => {
    it('renders sweep layer, micro-pill, and arrival class with zero inline style attributes and routes animationEnd by animationName', () => {
      const onSweepComplete = vi.fn();
      const onArrivalComplete = vi.fn();
      const onOpenPeek = vi.fn();

      const { container, rerender } = render(
        <BoardCard
          issue={baseIssue}
          stateGroup="started"
          onOpenPeek={onOpenPeek}
          onSweepComplete={onSweepComplete}
          onArrivalComplete={onArrivalComplete}
          liveActivity={{
            sweepSeq: 1,
            sweepPhase: 'a',
            tint: 'gate_approved',
            pillLabel: 'Gate passed',
            arrived: true,
            isTtlActive: true,
          }}
        />,
      );

      const card = screen.getByTestId('board-card-KAN-142');
      const sweepLayer = screen.getByTestId('board-card-sweep-KAN-142');
      const sheen = sweepLayer.querySelector<HTMLElement>('.board-card-sweep-sheen');
      if (!sheen) throw new Error('missing sheen');
      const pill = screen.getByTestId('board-card-live-pill-KAN-142');

      expect(card.className).toContain('board-card--sweep-tint-gate-approved');
      expect(card.className).toContain('board-card--arrived');
      expect(card.getAttribute('data-arrived')).toBe('true');
      expect(sweepLayer.getAttribute('data-sweep-seq')).toBe('1');
      expect(sweepLayer.getAttribute('data-sweep-phase')).toBe('a');
      expect(sweepLayer.getAttribute('data-sweep-tint')).toBe('gate_approved');
      expect(sheen.className).toContain('board-card-sweep-sheen--a');
      expect(pill.textContent).toBe('Gate passed');
      expect(pill.className).toContain('board-card-live-pill--gate-approved');

      // Zero inline style attributes on card, sweep layer, sheen, or live pill
      expect(container.querySelectorAll('.board-card[style], .board-card-sweep-layer[style], .board-card-sweep-sheen[style], .board-card-live-pill[style]').length).toBe(0);

      // Start a flip and verify sweep/arrival animationEnd does NOT clear flipDirection
      fireEvent.click(card);
      expect(card.className).toContain('board-card--flipping-forward');
      // Arrival class is suppressed while flipping
      expect(card.className).not.toContain('board-card--arrived');

      // Non-matching sheen animationName does not notify sweep completion
      fireAnimationEnd(sheen, 'unrelated');
      expect(onSweepComplete).not.toHaveBeenCalled();

      // Matching sweep animationEnd notifies onSweepComplete and keeps flip active
      fireAnimationEnd(sheen, 'kb-card-sweep-a');
      expect(onSweepComplete).toHaveBeenCalledWith('KAN-142', 1);
      expect(card.className).toContain('board-card--flipping-forward');

      // Arrival animationEnd calls onArrivalComplete without clearing flip
      fireAnimationEnd(card, 'kb-card-arrive');
      expect(onArrivalComplete).toHaveBeenCalledWith('KAN-142');
      expect(card.className).toContain('board-card--flipping-forward');

      // Flip animationEnd clears flip
      fireAnimationEnd(card, 'kb-board-card-flip-y');
      expect(card.className).not.toContain('board-card--flipping-forward');

      // Alternating phase b renders kb-card-sweep-b class and preserves active card distinguishability
      rerender(
        <BoardCard
          issue={baseIssue}
          stateGroup="started"
          isActive={true}
          onSweepComplete={onSweepComplete}
          liveActivity={{
            sweepSeq: 2,
            sweepPhase: 'b',
            tint: 'gate_rejected',
            pillLabel: 'Gate vetoed - Moved to Todo',
            arrived: false,
            isTtlActive: true,
          }}
        />,
      );
      expect(card.className).toContain('board-card--active');
      expect(card.className).toContain('board-card--sweep-tint-gate-rejected');
      expect(screen.getByTestId('board-card-sweep-KAN-142').querySelector('.board-card-sweep-sheen--b')).not.toBeNull();
      expect(screen.getByTestId('board-card-live-pill-KAN-142').textContent).toBe('Gate vetoed - Moved to Todo');

      // Exercise React synthetic onAnimationEnd path (webkitAnimationEnd in jsdom) for sheen, arrival, and flip
      onSweepComplete.mockClear();
      onArrivalComplete.mockClear();
      const sheenB = screen.getByTestId('board-card-sweep-KAN-142').querySelector<HTMLElement>('.board-card-sweep-sheen');
      if (!sheenB) throw new Error('missing sheenB');
      fireAnimationEnd(sheenB, 'kb-card-sweep-b', 'webkitAnimationEnd');
      expect(onSweepComplete).toHaveBeenCalledWith('KAN-142', 2);

      rerender(
        <BoardCard
          issue={baseIssue}
          stateGroup="started"
          isActive={false}
          onOpenPeek={onOpenPeek}
          onArrivalComplete={onArrivalComplete}
          liveActivity={{
            sweepSeq: null,
            sweepPhase: null,
            tint: 'update',
            pillLabel: null,
            arrived: true,
            isTtlActive: false,
          }}
        />,
      );
      fireAnimationEnd(card, 'kb-card-arrive', 'webkitAnimationEnd');
      expect(onArrivalComplete).toHaveBeenCalledWith('KAN-142');
      fireEvent.click(card);
      expect(card.className).toContain('board-card--flipping-forward');
      fireAnimationEnd(card, 'kb-board-card-flip-y', 'webkitAnimationEnd');
      expect(card.className).not.toContain('board-card--flipping-forward');
    });
  });

  describe('KAN-926 handle normalization and unified agent display', () => {
    it('normalizes @alex_rivera, @@double_at, and plain_user handles without double-@ prefix', () => {
      const normalizedIssue: BoardIssue = {
        ...baseIssue,
        key: 'KAN-926',
        assignees: [
          { id: 'u-alex', handle: '@alex_rivera' },
          { id: 'u-double', handle: '@@double_at' },
          { id: 'u-plain', handle: 'plain_user' },
          { id: 'u-empty-at', handle: '   @@   ' },
          { id: 'u-empty-at-name', handle: '   @@   ', display_name: 'Recovered Name' },
        ],
      };

      const { container } = render(<BoardCard issue={normalizedIssue} stateGroup="started" />);

      expect(screen.getByText('@alex_rivera')).toBeDefined();
      expect(screen.getByText('@double_at')).toBeDefined();
      expect(screen.getByText('@plain_user')).toBeDefined();
      expect(screen.getByText('@user')).toBeDefined();
      expect(screen.getByText('@Recovered Name')).toBeDefined();
      expect(container.textContent).not.toContain('@@');
    });

    it('renders AGENT display_name with normalized @handle tooltip and zero @@', () => {
      const agentIssue: BoardIssue = {
        ...baseIssue,
        key: 'KAN-926A',
        assignees: [
          {
            id: 'a-qa',
            is_agent: true,
            display_name: 'QA Sentinel Bot',
            handle: '@qasentinelbot',
          },
          {
            id: 'a-only-handle',
            is_agent: true,
            handle: '@@bot_only',
          },
          {
            id: 'a-same-handle',
            is_agent: true,
            name: '@bot_same',
            handle: '@bot_same',
          },
          {
            id: 'a-typed-agent',
            type: 'AGENT',
            display_name: 'Typed Sentinel',
            handle: '@@typed_sentinel',
          } as BoardAssignee,
        ],
      };

      const { container } = render(<BoardCard issue={agentIssue} stateGroup="started" />);

      const qaChipText = screen.getByText('QA Sentinel Bot');
      expect(qaChipText).toBeDefined();
      expect(qaChipText.closest('.board-card-chip')?.getAttribute('title')).toBe(
        'QA Sentinel Bot (@qasentinelbot)',
      );
      expect(screen.getByText('@bot_only')).toBeDefined();
      expect(screen.getByText('@bot_same')).toBeDefined();
      const typedChipText = screen.getByText('Typed Sentinel');
      expect(typedChipText.closest('.board-card-chip')?.getAttribute('title')).toBe(
        'Typed Sentinel (@typed_sentinel)',
      );
      expect(container.textContent).not.toContain('@@');
    });

    it('applies valid custom state accent color and supports touch reorder popover actions', () => {
      const onStateTransition = vi.fn();
      const onKeyboardMove = vi.fn();
      const accentedIssue: BoardIssue = {
        ...baseIssue,
        state: {
          id: 'state-started',
          name: 'In Progress',
          group: 'started',
          color_hex: '#12AB34',
        },
      };

      render(
        <BoardCard
          issue={accentedIssue}
          stateGroup="started"
          onStateTransition={onStateTransition}
          onKeyboardMove={onKeyboardMove}
          projectStates={[
            { id: 'state-todo', name: 'To Do', group: 'unstarted', sort_order: 1 },
            { id: 'state-started', name: 'In Progress', group: 'started', sort_order: 2 },
          ]}
        />,
      );

      const card = screen.getByTestId('board-card-KAN-142');
      expect(card.style.getPropertyValue('--card-state-accent')).toBe('#12AB34');

      // Open touch popover via quick move button
      fireEvent.click(screen.getByTestId('board-card-touch-action-KAN-142'));
      expect(screen.getByTestId('touch-reorder-popover')).toBeDefined();

      // Close via close button
      fireEvent.click(screen.getByTestId('touch-reorder-close-btn'));
      expect(screen.queryByTestId('touch-reorder-popover')).toBeNull();

      // Reopen and select a state (triggers onSelectState and onApplyMove)
      fireEvent.click(screen.getByTestId('board-card-touch-action-KAN-142'));
      const todoBtn = screen.getByRole('radio', { name: /To Do/i });
      fireEvent.click(todoBtn);
      expect(onStateTransition).toHaveBeenCalledWith('KAN-142', 'state-todo');
      expect(onKeyboardMove).toHaveBeenCalledWith(accentedIssue, 'down');

      // Exercise issue-level aging WIP fields and default projectStates fallback in touch popover
      const agingIssue: BoardIssue = {
        ...baseIssue,
        age_in_current_state_hours: 72,
        column_p85_age_hours: 24,
      };
      render(
        <BoardCard
          issue={agingIssue}
          stateGroup="started"
          onStateTransition={onStateTransition}
          onKeyboardMove={onKeyboardMove}
        />,
      );
      expect(screen.getByTestId('aging-wip-KAN-142')).toBeDefined();
      const touchBtns = screen.getAllByTestId('board-card-touch-action-KAN-142');
      const secondTouchBtn = touchBtns[1];
      if (!secondTouchBtn) throw new Error('Missing second touch action button');
      fireEvent.click(secondTouchBtn);
      fireEvent.click(screen.getByTestId('touch-rank-top'));
      fireEvent.click(screen.getByTestId('touch-reorder-apply-btn'));
      expect(onKeyboardMove).toHaveBeenCalledWith(agingIssue, 'up');

      // Exercise aging warning without hours and state popover fallback branches
      render(
        <BoardCard
          issue={{
            id: 'iss-bare',
            key: 'KAN-BARE',
            summary: 'Bare card',
            state_id: 'state-started',
            board_rank: '0000000000000003',
          }}
          stateGroup="started"
          isAgingWarning={true}
          liveActivity={{
            sweepSeq: null,
            sweepPhase: null,
            tint: 'update',
            pillLabel: 'Updated',
            arrived: false,
            isTtlActive: false,
          }}
        />,
      );
      expect(screen.getByTestId('aging-wip-KAN-BARE').textContent).toContain('Aging WIP');
      expect(screen.getByTestId('board-card-live-pill-KAN-BARE').textContent).toBe('Updated');
      fireEvent.click(screen.getByTestId('board-card-state-btn-KAN-BARE'));
    });

    it('renders monochrome currentColor SVG priority icons without OS emoji color bleed (KAN-928)', () => {
      const levels: { slug: string; label: string }[] = [
        { slug: 'urgent', label: 'Urgent' },
        { slug: 'high', label: 'High' },
        { slug: 'medium', label: 'Medium' },
        { slug: 'low', label: 'Low' },
      ];

      for (const lvl of levels) {
        const { unmount } = render(
          <BoardCard
            issue={{
              ...baseIssue,
              key: `KAN-P-${lvl.slug}`,
              priority: { id: `p-${lvl.slug}`, label: lvl.label, slug: lvl.slug },
            }}
            stateGroup="started"
          />,
        );

        const icon = screen.getByTestId(`priority-KAN-P-${lvl.slug}`);
        expect(icon.getAttribute('data-priority-icon')).toBe(lvl.slug);
        const svg = icon.querySelector('svg');
        expect(svg).not.toBeNull();
        expect(svg?.getAttribute('stroke')).toBe('currentColor');
        expect(icon.textContent).toBe('');
        const pill = screen.getByTestId(`priority-pill-KAN-P-${lvl.slug}`);
        expect(pill.classList.contains(`board-card-priority-pill--${lvl.slug}`)).toBe(true);
        expect(pill.getAttribute('title')).toBe(`Priority: ${lvl.label}`);
        unmount();
      }
    });

    it('renders tripped veto lock pill, stops card click bubbling, and gates Clear Veto Lock on human admins (KAN-984)', () => {
      const onOpenPeek = vi.fn();
      const trippedIssue: BoardIssue = {
        ...baseIssue,
        key: 'KAN-984',
        rework_tripped_at: '2026-12-31T00:00:00Z',
        rework_rejection_streak: 3,
        rework_max_attempts: 3,
        rework_remaining_attempts: 0,
        capabilities: ['VIEW', 'EDIT', 'TRANSITION'],
      };

      const { rerender } = render(
        <BoardCard
          issue={trippedIssue}
          stateGroup="started"
          isHumanUser={false}
          onOpenPeek={onOpenPeek}
        />,
      );

      const pill = screen.getByTestId('gate-tripped-KAN-984');
      fireEvent.click(pill);
      fireEvent.pointerDown(pill);
      fireEvent.keyDown(pill, { key: 'a' });
      expect(onOpenPeek).not.toHaveBeenCalled();

      // Agent user must NOT see Clear Veto Lock button
      fireEvent.focus(pill);
      expect(screen.queryByTestId('clear-veto-lock-btn-KAN-984')).toBeNull();

      // Read-only viewer must NOT see Clear Veto Lock button
      rerender(
        <BoardCard
          issue={{ ...trippedIssue, capabilities: ['VIEW'] }}
          stateGroup="started"
          isHumanUser={true}
          onOpenPeek={onOpenPeek}
        />,
      );
      fireEvent.focus(screen.getByTestId('gate-tripped-KAN-984'));
      expect(screen.queryByTestId('clear-veto-lock-btn-KAN-984')).toBeNull();

      // MEMBER without ADMIN must NOT see Clear Veto Lock button
      rerender(
        <BoardCard
          issue={{ ...trippedIssue, capabilities: ['VIEW', 'EDIT', 'TRANSITION'] }}
          stateGroup="started"
          isHumanUser={true}
          onOpenPeek={onOpenPeek}
        />,
      );
      fireEvent.focus(screen.getByTestId('gate-tripped-KAN-984'));
      expect(screen.queryByTestId('clear-veto-lock-btn-KAN-984')).toBeNull();

      // Omitted capabilities (undefined) must NOT see Clear Veto Lock button
      rerender(
        <BoardCard
          issue={{ ...trippedIssue, capabilities: undefined }}
          stateGroup="started"
          isHumanUser={true}
          onOpenPeek={onOpenPeek}
        />,
      );
      fireEvent.focus(screen.getByTestId('gate-tripped-KAN-984'));
      expect(screen.queryByTestId('clear-veto-lock-btn-KAN-984')).toBeNull();

      // Unhydrated cachedMe (undefined) with omitted isHumanUser prop must fail closed
      rerender(
        <BoardCard
          issue={{ ...trippedIssue, capabilities: ['VIEW', 'EDIT', 'TRANSITION', 'ADMIN'] }}
          stateGroup="started"
          onOpenPeek={onOpenPeek}
        />,
      );
      fireEvent.focus(screen.getByTestId('gate-tripped-KAN-984'));
      expect(screen.queryByTestId('clear-veto-lock-btn-KAN-984')).toBeNull();

      // Human admin with ADMIN + EDIT + TRANSITION sees Clear Veto Lock button and opens ClearVetoLockModal without opening peek
      rerender(
        <BoardCard
          issue={{ ...trippedIssue, capabilities: ['VIEW', 'EDIT', 'TRANSITION', 'ADMIN'] }}
          stateGroup="started"
          isHumanUser={true}
          onOpenPeek={onOpenPeek}
        />,
      );
      fireEvent.focus(screen.getByTestId('gate-tripped-KAN-984'));
      fireEvent.click(screen.getByTestId('clear-veto-lock-btn-KAN-984'));
      expect(screen.getByTestId('clear-veto-lock-modal')).toBeDefined();
      expect(onOpenPeek).not.toHaveBeenCalled();

      // Escape closes modal
      fireEvent.keyDown(screen.getByTestId('clear-veto-lock-modal'), { key: 'Escape' });
      expect(screen.queryByTestId('clear-veto-lock-modal')).toBeNull();
    });

    it('submits POST reset-rework-breaker and clears lock when confirming Clear Veto Lock modal (KAN-984)', async () => {
      const onVetoLockCleared = vi.fn();
      const postSpy = vi.spyOn(apiClient, 'post').mockResolvedValue({ status: 'reset' });
      const trippedIssue: BoardIssue = {
        ...baseIssue,
        key: 'KAN-984',
        rework_tripped_at: '2026-12-31T00:00:00Z',
        rework_rejection_streak: 3,
        rework_max_attempts: 3,
        rework_remaining_attempts: 0,
        capabilities: ['VIEW', 'EDIT', 'TRANSITION', 'ADMIN'],
      };

      render(
        <BoardCard
          issue={trippedIssue}
          stateGroup="started"
          isHumanUser={true}
          onVetoLockCleared={onVetoLockCleared}
        />,
      );

      fireEvent.focus(screen.getByTestId('gate-tripped-KAN-984'));
      fireEvent.click(screen.getByTestId('clear-veto-lock-btn-KAN-984'));
      expect(screen.getByTestId('clear-veto-lock-modal')).toBeDefined();

      fireEvent.change(screen.getByTestId('clear-veto-lock-note-input'), {
        target: { value: 'Root cause resolved' },
      });
      fireEvent.click(screen.getByTestId('clear-veto-lock-confirm-btn'));

      await waitFor(() => {
        expect(postSpy).toHaveBeenCalledWith(
          '/api/v1/issues/{issue_key}/reset-rework-breaker',
          expect.objectContaining({
            params: { issue_key: 'KAN-984' },
            body: { note: 'Root cause resolved' },
          }),
        );
        expect(onVetoLockCleared).toHaveBeenCalledWith('KAN-984');
        expect(screen.queryByTestId('clear-veto-lock-modal')).toBeNull();
      });

      postSpy.mockRestore();
    });
  });

  describe('KAN-985 text drag and synthetic post-drag click guard', () => {
    it('sets draggable="false" on key anchor, summary anchor, and priority icon while preserving href, modifiers, and Enter', () => {
      const onOpenPeek = vi.fn();
      render(
        <BoardCard
          issue={baseIssue}
          stateGroup="started"
          workspaceSlug="acme"
          projectKey="KAN"
          onOpenPeek={onOpenPeek}
        />,
      );

      const keyLink = screen.getByTestId('board-card-key-KAN-142');
      const summaryLink = screen.getByTestId('board-card-summary-KAN-142');
      const priorityIcon = screen.getByTestId('priority-KAN-142');

      expect(keyLink.getAttribute('draggable')).toBe('false');
      expect(summaryLink.getAttribute('draggable')).toBe('false');
      expect(priorityIcon.getAttribute('draggable')).toBe('false');
      expect(keyLink.getAttribute('href')).toBe('/w/acme/p/KAN/issues/KAN-142');
      expect(summaryLink.getAttribute('href')).toBe('/w/acme/p/KAN/issues/KAN-142');

      // Meta+Click (Cmd+Click) is NOT prevented
      const metaClick = new MouseEvent('click', {
        bubbles: true,
        cancelable: true,
        button: 0,
        metaKey: true,
      });
      const metaPrevent = vi.spyOn(metaClick, 'preventDefault');
      summaryLink.dispatchEvent(metaClick);
      expect(metaPrevent).not.toHaveBeenCalled();
      expect(onOpenPeek).not.toHaveBeenCalled();

      // Right-click (button 2) is NOT prevented
      const rightClick = new MouseEvent('click', {
        bubbles: true,
        cancelable: true,
        button: 2,
      });
      const rightPrevent = vi.spyOn(rightClick, 'preventDefault');
      keyLink.dispatchEvent(rightClick);
      expect(rightPrevent).not.toHaveBeenCalled();
      expect(onOpenPeek).not.toHaveBeenCalled();

      // Enter key still opens peek
      fireEvent.keyDown(screen.getByTestId('board-card-KAN-142'), { key: 'Enter' });
      expect(onOpenPeek).toHaveBeenCalledWith('KAN-142');
    });

    it('does not suppress dragstart at the card root and blocks synthetic post-drag click navigation', () => {
      const onOpenPeek = vi.fn();
      let capturedOnDragStart: (() => void) | undefined;
      const mockDraggable: typeof draggable = (opts) => {
        capturedOnDragStart = opts.onDragStart
          ? () => {
              opts.onDragStart?.({
                location: {} as never,
                source: {} as never,
              });
            }
          : undefined;
        return () => {
          /* cleanup */
        };
      };

      render(
        <BoardCard
          issue={baseIssue}
          stateGroup="started"
          onOpenPeek={onOpenPeek}
          draggableFactory={mockDraggable}
        />,
      );

      const card = screen.getByTestId('board-card-KAN-142');
      const summaryLink = screen.getByTestId('board-card-summary-KAN-142');

      // 1. dragstart at root is NOT suppressed
      const dragStartEvent = new Event('dragstart', { bubbles: true, cancelable: true });
      card.dispatchEvent(dragStartEvent);
      expect(dragStartEvent.defaultPrevented).toBe(false);

      // Synthetic click immediately after dragstart on summary anchor is suppressed
      fireEvent.click(summaryLink);
      expect(onOpenPeek).not.toHaveBeenCalled();

      // 2. Pragmatic DnD onDragStart also blocks synthetic post-drag click on card body
      expect(capturedOnDragStart).toBeDefined();
      capturedOnDragStart?.();
      fireEvent.click(card);
      expect(onOpenPeek).not.toHaveBeenCalled();

      // 3. New pointerdown resets guard so genuine click opens peek again
      fireEvent.pointerDown(card);
      fireEvent.click(card);
      expect(onOpenPeek).toHaveBeenCalledWith('KAN-142');

      // 4. Pre-prevented click does not toggle peek
      onOpenPeek.mockClear();
      const preventedClick = new MouseEvent('click', { bubbles: true, cancelable: true });
      preventedClick.preventDefault();
      card.dispatchEvent(preventedClick);
      expect(onOpenPeek).not.toHaveBeenCalled();
    });
  });
});
