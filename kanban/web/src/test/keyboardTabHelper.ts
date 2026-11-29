// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import { getFocusableElements } from '../features/drawer/useFocusTrap';

export interface PressTabOptions {
  shiftKey?: boolean | undefined;
}

/**
 * Zero-dependency helper simulating browser Tab / Shift+Tab progression within a
 * container in JSDOM unit tests (KAN-560). Dispatches a real bubbling/cancelable
 * keydown event first so useFocusTrap handlers execute, then advances focus
 * to the next tabbable element when the event is not defaultPrevented.
 */
export function pressTab(
  container: HTMLElement,
  opts?: PressTabOptions,
): HTMLElement | null {
  const shiftKey = opts?.shiftKey ?? false;
  const active =
    document.activeElement instanceof HTMLElement ? document.activeElement : null;
  const dispatchTarget = active && container.contains(active) ? active : container;

  const event = new KeyboardEvent('keydown', {
    key: 'Tab',
    code: 'Tab',
    shiftKey,
    bubbles: true,
    cancelable: true,
  });

  const notPrevented = dispatchTarget.dispatchEvent(event);
  if (!notPrevented) {
    return document.activeElement instanceof HTMLElement ? document.activeElement : null;
  }

  const focusables = getFocusableElements(container);
  if (focusables.length === 0) {
    return document.activeElement instanceof HTMLElement ? document.activeElement : null;
  }

  const currentIdx = active ? focusables.indexOf(active) : -1;
  let nextIdx: number;
  if (currentIdx === -1) {
    nextIdx = shiftKey ? focusables.length - 1 : 0;
  } else if (shiftKey) {
    nextIdx = (currentIdx - 1 + focusables.length) % focusables.length;
  } else {
    nextIdx = (currentIdx + 1) % focusables.length;
  }

  const nextEl = focusables[nextIdx] ?? null;
  nextEl?.focus();
  return nextEl;
}
