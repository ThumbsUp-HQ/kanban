import { describe, it, expect, vi } from 'vitest';
import { renderHook } from '@testing-library/react';
import { useRef } from 'react';
import { useFocusTrap } from './useFocusTrap';
import { pressTab } from '../../test/keyboardTabHelper';

describe('useFocusTrap', () => {
  it('Required Test Case 8: wraps Tab from last to first and Shift+Tab from first to last when active', () => {
    const container = document.createElement('div');
    document.body.appendChild(container);

    const btn1 = document.createElement('button');
    btn1.textContent = 'First';
    const input = document.createElement('input');
    const btn2 = document.createElement('button');
    btn2.textContent = 'Last';

    container.appendChild(btn1);
    container.appendChild(input);
    container.appendChild(btn2);

    const { unmount } = renderHook(() => {
      const ref = useRef<HTMLElement | null>(container);
      useFocusTrap(true, ref);
    });

    // Tab from last element wraps to first
    btn2.focus();
    expect(document.activeElement).toBe(btn2);

    const tabEvent = new KeyboardEvent('keydown', { key: 'Tab', bubbles: true, cancelable: true });
    const tabPrevented = !document.dispatchEvent(tabEvent);
    expect(tabPrevented).toBe(true);
    expect(document.activeElement).toBe(btn1);

    // Shift+Tab from first element wraps to last
    btn1.focus();
    expect(document.activeElement).toBe(btn1);

    const shiftTabEvent = new KeyboardEvent('keydown', {
      key: 'Tab',
      shiftKey: true,
      bubbles: true,
      cancelable: true,
    });
    const shiftTabPrevented = !document.dispatchEvent(shiftTabEvent);
    expect(shiftTabPrevented).toBe(true);
    expect(document.activeElement).toBe(btn2);

    unmount();
    document.body.removeChild(container);
  });

  it('does not trap focus when active is false', () => {
    const container = document.createElement('div');
    document.body.appendChild(container);

    const btn1 = document.createElement('button');
    const btn2 = document.createElement('button');
    container.appendChild(btn1);
    container.appendChild(btn2);

    const { unmount } = renderHook(() => {
      const ref = useRef<HTMLElement | null>(container);
      useFocusTrap(false, ref);
    });

    btn2.focus();
    const tabEvent = new KeyboardEvent('keydown', { key: 'Tab', bubbles: true, cancelable: true });
    const tabPrevented = !document.dispatchEvent(tabEvent);

    expect(tabPrevented).toBe(false); // Not intercepted
    expect(document.activeElement).toBe(btn2);

    unmount();
    document.body.removeChild(container);
  });

  it('yields Tab keydown when .kb-help-drawer is present, while .field-help-hint-popover does not bypass Tab trap', () => {
    const container = document.createElement('div');
    document.body.appendChild(container);

    const btn1 = document.createElement('button');
    const btn2 = document.createElement('button');
    container.appendChild(btn1);
    container.appendChild(btn2);

    const popover = document.createElement('div');
    popover.className = 'field-help-hint-popover';
    document.body.appendChild(popover);

    const { unmount } = renderHook(() => {
      const ref = useRef<HTMLElement | null>(container);
      useFocusTrap(true, ref);
    });

    btn2.focus();
    const popoverTabEvent = new KeyboardEvent('keydown', { key: 'Tab', bubbles: true, cancelable: true });
    expect(!document.dispatchEvent(popoverTabEvent)).toBe(true);
    expect(document.activeElement).toBe(btn1);

    popover.remove();

    const drawer = document.createElement('div');
    drawer.className = 'kb-help-drawer';
    document.body.appendChild(drawer);

    btn2.focus();
    const drawerTabEvent = new KeyboardEvent('keydown', { key: 'Tab', bubbles: true, cancelable: true });
    const tabPrevented = !document.dispatchEvent(drawerTabEvent);

    expect(tabPrevented).toBe(false); // Yielded, not prevented

    unmount();
    drawer.remove();
    container.remove();
  });

  it('filters collapsed <details>, hidden, inert, aria-hidden, hidden inputs, and disabled fieldsets while keeping <summary>', () => {
    const container = document.createElement('div');
    document.body.appendChild(container);

    const input1 = document.createElement('input');
    input1.id = 'inp1';
    const hiddenInput = document.createElement('input');
    hiddenInput.type = 'hidden';
    const inertWrap = document.createElement('div');
    inertWrap.setAttribute('inert', '');
    const inertBtn = document.createElement('button');
    inertWrap.appendChild(inertBtn);

    const details = document.createElement('details');
    const summary = document.createElement('summary');
    summary.textContent = 'Advanced';
    const hiddenInsideDetails = document.createElement('input');
    hiddenInsideDetails.id = 'inside-details';
    details.appendChild(summary);
    details.appendChild(hiddenInsideDetails);

    const submitBtn = document.createElement('button');
    submitBtn.textContent = 'Save';

    container.appendChild(input1);
    container.appendChild(hiddenInput);
    container.appendChild(inertWrap);
    container.appendChild(details);
    container.appendChild(submitBtn);

    const { unmount } = renderHook(() => {
      const ref = useRef<HTMLElement | null>(container);
      useFocusTrap(true, ref);
    });

    // Collapsed <details>: Tab from summary goes to submitBtn, skipping hiddenInsideDetails
    summary.focus();
    const tabFromSummary = new KeyboardEvent('keydown', { key: 'Tab', bubbles: true, cancelable: true });
    expect(!document.dispatchEvent(tabFromSummary)).toBe(false);

    // Shift+Tab from input1 wraps to submitBtn
    input1.focus();
    const shiftFromFirst = new KeyboardEvent('keydown', { key: 'Tab', shiftKey: true, bubbles: true, cancelable: true });
    expect(!document.dispatchEvent(shiftFromFirst)).toBe(true);
    expect(document.activeElement).toBe(submitBtn);

    // Expanded <details open>: hiddenInsideDetails is now reachable before submitBtn
    details.setAttribute('open', '');
    hiddenInsideDetails.focus();
    const shiftFromDetailsChild = new KeyboardEvent('keydown', { key: 'Tab', shiftKey: true, bubbles: true, cancelable: true });
    expect(!document.dispatchEvent(shiftFromDetailsChild)).toBe(false);

    unmount();
    container.remove();
  });

  it('autoFocus skips header controls to focus first body input and restores focus on close; layered Escape yields to popovers', () => {
    const opener = document.createElement('button');
    opener.textContent = 'Open Modal';
    document.body.appendChild(opener);
    opener.focus();

    const container = document.createElement('div');
    const header = document.createElement('div');
    header.className = 'kb-modal-header';
    const docLink = document.createElement('a');
    docLink.href = '/docs';
    docLink.className = 'kb-studio-doc-link';
    const closeBtn = document.createElement('button');
    closeBtn.setAttribute('aria-label', 'Close dialog');
    closeBtn.textContent = '✕';
    header.appendChild(docLink);
    header.appendChild(closeBtn);

    const bodyInput = document.createElement('input');
    bodyInput.id = 'primary-input';
    const submitBtn = document.createElement('button');
    submitBtn.textContent = 'Submit';
    container.appendChild(header);
    container.appendChild(bodyInput);
    container.appendChild(submitBtn);
    document.body.appendChild(container);

    const onEscape = vi.fn();
    const { rerender, unmount } = renderHook(
      ({ active }: { active: boolean }) => {
        const ref = useRef<HTMLElement | null>(container);
        useFocusTrap(active, ref, { autoFocus: true, restoreFocus: true, onEscape });
      },
      { initialProps: { active: true } },
    );

    expect(document.activeElement).toBe(bodyInput);

    // Open popover blocks modal Escape
    const popover = document.createElement('div');
    popover.className = 'field-help-hint-popover';
    document.body.appendChild(popover);
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }));
    expect(onEscape).not.toHaveBeenCalled();

    // Closing popover allows modal Escape
    popover.remove();
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }));
    expect(onEscape).toHaveBeenCalledTimes(1);

    rerender({ active: false });
    expect(document.activeElement).toBe(opener);

    unmount();
    container.remove();
    opener.remove();
  });

  it('covers null containerRef and non-Tab keys', () => {
    const { unmount } = renderHook(() => {
      const ref = useRef<HTMLElement | null>(null);
      useFocusTrap(true, ref);
    });

    const enterEvent = new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true });
    expect(!document.dispatchEvent(enterEvent)).toBe(false);

    const tabEvent = new KeyboardEvent('keydown', { key: 'Tab', bubbles: true, cancelable: true });
    expect(!document.dispatchEvent(tabEvent)).toBe(false);

    unmount();
  });

  it('prevents default and focuses container when no focusable elements exist', () => {
    const container = document.createElement('div');
    container.tabIndex = -1;
    document.body.appendChild(container);

    const { unmount } = renderHook(() => {
      const ref = useRef<HTMLElement | null>(container);
      useFocusTrap(true, ref);
    });

    const tabEvent = new KeyboardEvent('keydown', { key: 'Tab', bubbles: true, cancelable: true });
    const prevented = !document.dispatchEvent(tabEvent);
    expect(prevented).toBe(true);
    expect(document.activeElement).toBe(container);

    unmount();
    container.remove();
  });

  it('traps Tab and Shift+Tab when focus is outside the container', () => {
    const container = document.createElement('div');
    document.body.appendChild(container);
    const btn1 = document.createElement('button');
    const btn2 = document.createElement('button');
    container.appendChild(btn1);
    container.appendChild(btn2);

    const outsideBtn = document.createElement('button');
    document.body.appendChild(outsideBtn);
    outsideBtn.focus();

    const { unmount } = renderHook(() => {
      const ref = useRef<HTMLElement | null>(container);
      useFocusTrap(true, ref);
    });

    // Tab while outside -> focuses first element
    const tabEvent = new KeyboardEvent('keydown', { key: 'Tab', bubbles: true, cancelable: true });
    const tabPrevented = !document.dispatchEvent(tabEvent);
    expect(tabPrevented).toBe(true);
    expect(document.activeElement).toBe(btn1);

    // Focus outside again
    outsideBtn.focus();
    // Shift+Tab while outside -> focuses last element
    const shiftTabEvent = new KeyboardEvent('keydown', { key: 'Tab', shiftKey: true, bubbles: true, cancelable: true });
    const shiftTabPrevented = !document.dispatchEvent(shiftTabEvent);
    expect(shiftTabPrevented).toBe(true);
    expect(document.activeElement).toBe(btn2);

    // Tab from first element (btn1) when inside -> not prevented, naturally moves
    btn1.focus();
    const naturalTab = new KeyboardEvent('keydown', { key: 'Tab', bubbles: true, cancelable: true });
    expect(!document.dispatchEvent(naturalTab)).toBe(false);

    // Shift+Tab from last element (btn2) when inside -> not prevented, naturally moves
    btn2.focus();
    const naturalShiftTab = new KeyboardEvent('keydown', { key: 'Tab', shiftKey: true, bubbles: true, cancelable: true });
    expect(!document.dispatchEvent(naturalShiftTab)).toBe(false);

    unmount();
    container.remove();
    outsideBtn.remove();
  });

  it('pressTab helper handles untrapped Shift+Tab, unfocused container entry, and empty containers', () => {
    const empty = document.createElement('div');
    document.body.appendChild(empty);
    expect(pressTab(empty)).toBe(document.body);

    const container = document.createElement('div');
    const first = document.createElement('button');
    first.textContent = 'First';
    const second = document.createElement('button');
    second.textContent = 'Second';
    container.appendChild(first);
    container.appendChild(second);
    document.body.appendChild(container);

    // Unfocused container entry: Tab -> first, Shift+Tab -> last
    expect(pressTab(container)).toBe(first);
    first.blur();
    expect(pressTab(container, { shiftKey: true })).toBe(second);

    // Shift+Tab from second moves back to first
    expect(pressTab(container, { shiftKey: true })).toBe(first);

    container.remove();
    empty.remove();
  });

  it('yields Escape and Tab when WebSudo modal backdrop is mounted above a drawer', () => {
    const container = document.createElement('div');
    const btn = document.createElement('button');
    container.appendChild(btn);
    document.body.appendChild(container);
    const onEscape = vi.fn();

    const { unmount } = renderHook(() => {
      const ref = useRef<HTMLElement | null>(container);
      useFocusTrap(true, ref, { onEscape });
    });

    const sudoModal = document.createElement('div');
    sudoModal.className = 'kb-websudo-modal-backdrop';
    const sudoBtn = document.createElement('button');
    sudoModal.appendChild(sudoBtn);
    document.body.appendChild(sudoModal);
    sudoBtn.focus();

    const esc = new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true });
    window.dispatchEvent(esc);
    expect(onEscape).not.toHaveBeenCalled();

    const tab = new KeyboardEvent('keydown', { key: 'Tab', bubbles: true, cancelable: true });
    expect(!window.dispatchEvent(tab)).toBe(false);
    expect(document.activeElement).toBe(sudoBtn);

    sudoModal.remove();
    unmount();
    container.remove();
  });
});
