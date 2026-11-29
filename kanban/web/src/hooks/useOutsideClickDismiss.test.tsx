import { useRef, useState } from 'react';
import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { useOutsideClickDismiss } from './useOutsideClickDismiss';

interface OutsideHarnessProps {
  isOpen: boolean;
  onDismiss: () => void;
  withExcludeRef?: boolean;
  shouldIgnoreTarget?: (target: EventTarget) => boolean;
}

function OutsideHarness({
  isOpen,
  onDismiss,
  withExcludeRef = false,
  shouldIgnoreTarget,
}: OutsideHarnessProps) {
  const panelRef = useRef<HTMLDivElement | null>(null);
  const triggerRef = useRef<HTMLButtonElement | null>(null);
  const [showEphemeral, setShowEphemeral] = useState(true);

  useOutsideClickDismiss({
    isOpen,
    refs: [panelRef],
    excludeRefs: withExcludeRef ? [triggerRef] : undefined,
    onDismiss,
    shouldIgnoreTarget,
  });

  return (
    <div>
      <button ref={triggerRef} type="button" data-testid="trigger">
        Trigger
      </button>
      <div data-testid="outside">Outside area</div>
      <div data-testid="ignored" className="ignored-target">
        Ignored area
      </div>
      {isOpen && (
        <div ref={panelRef} data-testid="panel">
          <input data-testid="panel-input" defaultValue="hello" />
          {showEphemeral && (
            <button
              type="button"
              data-testid="ephemeral-btn"
              onMouseDown={() => {
                setShowEphemeral(false);
              }}
            >
              Self-unmounting item
            </button>
          )}
        </div>
      )}
    </div>
  );
}

describe('useOutsideClickDismiss', () => {
  it('dismisses once on matching primary press and release outside refs', () => {
    const onDismiss = vi.fn();
    render(<OutsideHarness isOpen onDismiss={onDismiss} />);
    const outside = screen.getByTestId('outside');

    fireEvent.pointerDown(outside, { button: 0 });
    fireEvent.mouseDown(outside, { button: 0 });
    fireEvent.pointerUp(outside, { button: 0 });
    fireEvent.mouseUp(outside, { button: 0 });

    expect(onDismiss).toHaveBeenCalledTimes(1);
  });

  it('does not dismiss on mouseDown alone without matching mouseUp', () => {
    const onDismiss = vi.fn();
    render(<OutsideHarness isOpen onDismiss={onDismiss} />);
    const outside = screen.getByTestId('outside');

    fireEvent.mouseDown(outside, { button: 0 });

    expect(onDismiss).not.toHaveBeenCalled();
  });

  it('does not dismiss when drag starts inside panel and releases outside', () => {
    const onDismiss = vi.fn();
    render(<OutsideHarness isOpen onDismiss={onDismiss} />);
    const input = screen.getByTestId('panel-input');
    const outside = screen.getByTestId('outside');

    fireEvent.pointerDown(input, { button: 0 });
    fireEvent.mouseDown(input, { button: 0 });
    fireEvent.pointerUp(outside, { button: 0 });
    fireEvent.mouseUp(outside, { button: 0 });

    expect(onDismiss).not.toHaveBeenCalled();
  });

  it('does not dismiss when drag starts outside and releases inside panel', () => {
    const onDismiss = vi.fn();
    render(<OutsideHarness isOpen onDismiss={onDismiss} />);
    const input = screen.getByTestId('panel-input');
    const outside = screen.getByTestId('outside');

    fireEvent.pointerDown(outside, { button: 0 });
    fireEvent.mouseDown(outside, { button: 0 });
    fireEvent.pointerUp(input, { button: 0 });
    fireEvent.mouseUp(input, { button: 0 });

    expect(onDismiss).not.toHaveBeenCalled();
  });

  it('ignores clicks inside excludeRefs and shouldIgnoreTarget', () => {
    const onDismiss = vi.fn();
    render(
      <OutsideHarness
        isOpen
        onDismiss={onDismiss}
        withExcludeRef
        shouldIgnoreTarget={(target) =>
          target instanceof Element && target.classList.contains('ignored-target')
        }
      />,
    );
    const trigger = screen.getByTestId('trigger');
    const ignored = screen.getByTestId('ignored');

    fireEvent.mouseDown(trigger, { button: 0 });
    fireEvent.mouseUp(trigger, { button: 0 });
    expect(onDismiss).not.toHaveBeenCalled();

    fireEvent.mouseDown(ignored, { button: 0 });
    fireEvent.mouseUp(ignored, { button: 0 });
    expect(onDismiss).not.toHaveBeenCalled();
  });

  it('does not dismiss when a button inside the panel unmounts mid-click (detached DOM node guard)', () => {
    const onDismiss = vi.fn();
    render(<OutsideHarness isOpen onDismiss={onDismiss} />);
    const btn = screen.getByTestId('ephemeral-btn');

    fireEvent.pointerDown(btn, { button: 0 });
    fireEvent.mouseDown(btn, { button: 0 });
    // btn is now unmounted/detached; even dispatching mouseUp on the detached node or body must not dismiss
    fireEvent.mouseUp(btn, { button: 0 });
    fireEvent.mouseUp(document.body, { button: 0 });

    expect(onDismiss).not.toHaveBeenCalled();
  });

  it('ignores detached outside targets on press start or press end', () => {
    const onDismiss = vi.fn();
    render(<OutsideHarness isOpen onDismiss={onDismiss} />);
    const outside = screen.getByTestId('outside');
    const detached = document.createElement('div');

    // Detached target on press start dispatched via document
    const detachedStart = new MouseEvent('mousedown', { bubbles: true, button: 0 });
    Object.defineProperty(detachedStart, 'target', { value: detached });
    document.dispatchEvent(detachedStart);
    fireEvent.mouseUp(outside, { button: 0 });
    expect(onDismiss).not.toHaveBeenCalled();

    // Detached target on press end dispatched via document
    fireEvent.mouseDown(outside, { button: 0 });
    const detachedEnd = new MouseEvent('mouseup', { bubbles: true, button: 0 });
    Object.defineProperty(detachedEnd, 'target', { value: detached });
    document.dispatchEvent(detachedEnd);
    expect(onDismiss).not.toHaveBeenCalled();
  });

  it('ignores non-primary mouse buttons and resets on pointercancel / blur / closed state', () => {
    const onDismiss = vi.fn();
    const { rerender } = render(<OutsideHarness isOpen onDismiss={onDismiss} />);
    const outside = screen.getByTestId('outside');

    fireEvent.mouseDown(outside, { button: 2 });
    fireEvent.mouseUp(outside, { button: 2 });
    expect(onDismiss).not.toHaveBeenCalled();

    fireEvent.mouseDown(outside, { button: 0 });
    fireEvent.mouseUp(outside, { button: 1 });
    expect(onDismiss).not.toHaveBeenCalled();

    fireEvent.mouseDown(outside, { button: 0 });
    fireEvent(document, new Event('pointercancel'));
    fireEvent.mouseUp(outside, { button: 0 });
    expect(onDismiss).not.toHaveBeenCalled();

    fireEvent.mouseDown(outside, { button: 0 });
    fireEvent(window, new Event('blur'));
    fireEvent.mouseUp(outside, { button: 0 });
    expect(onDismiss).not.toHaveBeenCalled();

    rerender(<OutsideHarness isOpen={false} onDismiss={onDismiss} />);
    fireEvent.mouseDown(outside, { button: 0 });
    fireEvent.mouseUp(outside, { button: 0 });
    expect(onDismiss).not.toHaveBeenCalled();
  });
});
