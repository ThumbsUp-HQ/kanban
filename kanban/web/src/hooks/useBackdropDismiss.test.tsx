import { useRef, useState } from 'react';
import { act, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  isTargetInsideTopLevelOverlay,
  isTopLevelOverlayOpen,
  useBackdropDismiss,
} from './useBackdropDismiss';

interface HarnessProps {
  onDismiss: () => void;
  enabled?: boolean;
  shouldDismiss?: () => boolean;
  stopDialogPropagation?: boolean;
  useExternalRef?: boolean;
}

function BackdropHarness({
  onDismiss,
  enabled = true,
  shouldDismiss,
  stopDialogPropagation = false,
  useExternalRef = false,
}: HarnessProps) {
  const [text, setText] = useState('initial value');
  const externalRef = useRef<HTMLDivElement | null>(null);
  const backdropProps = useBackdropDismiss(onDismiss, {
    enabled,
    shouldDismiss,
    backdropRef: useExternalRef ? externalRef : undefined,
  });

  return (
    <div>
      <div
        data-testid="backdrop"
        ref={useExternalRef ? externalRef : backdropProps.ref}
        onPointerDown={backdropProps.onPointerDown}
        onMouseDown={backdropProps.onMouseDown}
        onPointerUp={backdropProps.onPointerUp}
        onMouseUp={backdropProps.onMouseUp}
        onClick={backdropProps.onClick}
      >
        <div
          data-testid="dialog"
          role="dialog"
          onPointerDown={
            stopDialogPropagation ? (e) => { e.stopPropagation(); } : undefined
          }
          onMouseDown={
            stopDialogPropagation ? (e) => { e.stopPropagation(); } : undefined
          }
          onClick={
            stopDialogPropagation ? (e) => { e.stopPropagation(); } : undefined
          }
        >
          <input
            data-testid="dialog-input"
            value={text}
            onChange={(e) => { setText(e.target.value); }}
          />
          <pre data-testid="dialog-pre">code snippet</pre>
        </div>
      </div>
    </div>
  );
}

describe('useBackdropDismiss', () => {
  afterEach(() => {
    vi.useRealTimers();
    document.body.innerHTML = '';
  });

  it('dismisses once on clean primary press and release on backdrop', () => {
    const onDismiss = vi.fn();
    render(<BackdropHarness onDismiss={onDismiss} />);
    const backdrop = screen.getByTestId('backdrop');

    fireEvent.pointerDown(backdrop, { button: 0 });
    fireEvent.mouseDown(backdrop, { button: 0 });
    fireEvent.pointerUp(backdrop, { button: 0 });
    fireEvent.mouseUp(backdrop, { button: 0 });
    fireEvent.click(backdrop, { button: 0, detail: 1 });

    expect(onDismiss).toHaveBeenCalledTimes(1);
  });

  it('supports synthetic RTL click on backdrop (origin idle, detail === 0)', () => {
    const onDismiss = vi.fn();
    render(<BackdropHarness onDismiss={onDismiss} />);
    const backdrop = screen.getByTestId('backdrop');

    fireEvent.click(backdrop);

    expect(onDismiss).toHaveBeenCalledTimes(1);
  });

  it('does not dismiss on detail >= 1 click when press origin was not backdrop', () => {
    const onDismiss = vi.fn();
    render(<BackdropHarness onDismiss={onDismiss} />);
    const backdrop = screen.getByTestId('backdrop');

    fireEvent.click(backdrop, { button: 0, detail: 1 });

    expect(onDismiss).not.toHaveBeenCalled();
  });

  it('blocks sloppy highlight drag from dialog input onto backdrop and preserves typed value', () => {
    const onDismiss = vi.fn();
    render(<BackdropHarness onDismiss={onDismiss} />);
    const backdrop = screen.getByTestId('backdrop');
    const input = screen.getByTestId('dialog-input');

    fireEvent.change(input, { target: { value: 'kept draft text' } });
    fireEvent.pointerDown(input, { button: 0 });
    fireEvent.mouseDown(input, { button: 0 });
    fireEvent.pointerUp(backdrop, { button: 0 });
    fireEvent.mouseUp(backdrop, { button: 0 });
    fireEvent.click(backdrop, { button: 0, detail: 1 });

    expect(onDismiss).not.toHaveBeenCalled();
    expect((input as HTMLInputElement).value).toBe('kept draft text');
  });

  it('blocks sloppy drag even when dialog stops propagation on pointerdown/mousedown/click', () => {
    const onDismiss = vi.fn();
    render(<BackdropHarness onDismiss={onDismiss} stopDialogPropagation />);
    const backdrop = screen.getByTestId('backdrop');
    const pre = screen.getByTestId('dialog-pre');

    fireEvent.pointerDown(pre, { button: 0 });
    fireEvent.mouseDown(pre, { button: 0 });
    fireEvent.pointerUp(backdrop, { button: 0 });
    fireEvent.mouseUp(backdrop, { button: 0 });
    fireEvent.click(backdrop, { button: 0, detail: 1 });

    expect(onDismiss).not.toHaveBeenCalled();
  });

  it('blocks drag starting on backdrop and releasing inside dialog', () => {
    const onDismiss = vi.fn();
    render(<BackdropHarness onDismiss={onDismiss} />);
    const backdrop = screen.getByTestId('backdrop');
    const input = screen.getByTestId('dialog-input');

    fireEvent.pointerDown(backdrop, { button: 0 });
    fireEvent.mouseDown(backdrop, { button: 0 });
    fireEvent.pointerUp(input, { button: 0 });
    fireEvent.mouseUp(input, { button: 0 });
    fireEvent.click(backdrop, { button: 0, detail: 1 });

    expect(onDismiss).not.toHaveBeenCalled();
  });

  it('allows clean backdrop click immediately after a rejected sloppy drag', () => {
    const onDismiss = vi.fn();
    render(<BackdropHarness onDismiss={onDismiss} />);
    const backdrop = screen.getByTestId('backdrop');
    const input = screen.getByTestId('dialog-input');

    fireEvent.pointerDown(input, { button: 0 });
    fireEvent.mouseDown(input, { button: 0 });
    fireEvent.pointerUp(backdrop, { button: 0 });
    fireEvent.mouseUp(backdrop, { button: 0 });
    fireEvent.click(backdrop, { button: 0, detail: 1 });
    expect(onDismiss).not.toHaveBeenCalled();

    fireEvent.pointerDown(backdrop, { button: 0 });
    fireEvent.mouseDown(backdrop, { button: 0 });
    fireEvent.pointerUp(backdrop, { button: 0 });
    fireEvent.mouseUp(backdrop, { button: 0 });
    fireEvent.click(backdrop, { button: 0, detail: 1 });
    expect(onDismiss).toHaveBeenCalledTimes(1);
  });

  it('resets sticky non-backdrop state on timer after drag released inside dialog, pointercancel, and window blur', () => {
    vi.useFakeTimers();
    const onDismiss = vi.fn();
    render(<BackdropHarness onDismiss={onDismiss} />);
    const backdrop = screen.getByTestId('backdrop');
    const input = screen.getByTestId('dialog-input');

    // Drag inside -> release inside without backdrop click, then timer drains
    fireEvent.mouseDown(input, { button: 0 });
    fireEvent.mouseUp(input, { button: 0 });
    act(() => {
      vi.runAllTimers();
    });
    fireEvent.click(backdrop);
    expect(onDismiss).toHaveBeenCalledTimes(1);

    // Drag inside -> pointercancel -> immediate synthetic click succeeds
    fireEvent.pointerDown(input, { button: 0 });
    fireEvent(document, new Event('pointercancel'));
    fireEvent.click(backdrop);
    expect(onDismiss).toHaveBeenCalledTimes(2);

    // Drag inside -> window.blur -> immediate synthetic click succeeds
    fireEvent.mouseDown(input, { button: 0 });
    fireEvent(window, new Event('blur'));
    fireEvent.click(backdrop);
    expect(onDismiss).toHaveBeenCalledTimes(3);
  });

  it('ignores middle and right mouse buttons', () => {
    const onDismiss = vi.fn();
    render(<BackdropHarness onDismiss={onDismiss} />);
    const backdrop = screen.getByTestId('backdrop');

    for (const button of [1, 2]) {
      fireEvent.pointerDown(backdrop, { button });
      fireEvent.mouseDown(backdrop, { button });
      fireEvent.pointerUp(backdrop, { button });
      fireEvent.mouseUp(backdrop, { button });
      fireEvent.click(backdrop, { button });
    }

    expect(onDismiss).not.toHaveBeenCalled();
  });

  it('respects enabled=false and shouldDismiss returning false', () => {
    const onDismiss = vi.fn();
    const { rerender } = render(
      <BackdropHarness onDismiss={onDismiss} enabled={false} />,
    );
    const backdrop = screen.getByTestId('backdrop');

    fireEvent.pointerDown(backdrop, { button: 0 });
    fireEvent.mouseDown(backdrop, { button: 0 });
    fireEvent.pointerUp(backdrop, { button: 0 });
    fireEvent.mouseUp(backdrop, { button: 0 });
    fireEvent.click(backdrop, { button: 0, detail: 1 });
    expect(onDismiss).not.toHaveBeenCalled();

    rerender(
      <BackdropHarness
        onDismiss={onDismiss}
        enabled
        shouldDismiss={() => false}
        useExternalRef
      />,
    );
    fireEvent.pointerDown(backdrop, { button: 0 });
    fireEvent.mouseDown(backdrop, { button: 0 });
    fireEvent.pointerUp(backdrop, { button: 0 });
    fireEvent.mouseUp(backdrop, { button: 0 });
    fireEvent.click(backdrop, { button: 0, detail: 1 });
    expect(onDismiss).not.toHaveBeenCalled();

    rerender(
      <BackdropHarness
        onDismiss={onDismiss}
        enabled
        shouldDismiss={() => true}
        useExternalRef
      />,
    );
    fireEvent.pointerDown(backdrop, { button: 0 });
    fireEvent.mouseDown(backdrop, { button: 0 });
    fireEvent.pointerUp(backdrop, { button: 0 });
    fireEvent.mouseUp(backdrop, { button: 0 });
    fireEvent.click(backdrop, { button: 0, detail: 1 });
    expect(onDismiss).toHaveBeenCalledTimes(1);
  });

  it('ignores click directly on child element when target !== currentTarget', () => {
    const onDismiss = vi.fn();
    render(<BackdropHarness onDismiss={onDismiss} />);
    const dialog = screen.getByTestId('dialog');

    fireEvent.click(dialog);

    expect(onDismiss).not.toHaveBeenCalled();
  });

  it('detects top-level overlays and overlay target containment', () => {
    expect(isTopLevelOverlayOpen()).toBe(false);
    expect(isTargetInsideTopLevelOverlay(document.body)).toBe(false);
    expect(isTargetInsideTopLevelOverlay(window)).toBe(false);

    const drawer = document.createElement('div');
    drawer.className = 'kb-help-drawer';
    const child = document.createElement('span');
    drawer.appendChild(child);
    document.body.appendChild(drawer);

    expect(isTopLevelOverlayOpen()).toBe(true);
    expect(isTargetInsideTopLevelOverlay(child)).toBe(true);
    expect(isTargetInsideTopLevelOverlay(document.body)).toBe(false);
  });
});
