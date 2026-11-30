import { useLayoutEffect, useRef } from 'react';
import type { RefObject } from 'react';

export interface UseOutsideClickDismissOptions {
  isOpen: boolean;
  refs: readonly RefObject<HTMLElement | null>[];
  excludeRefs?: readonly RefObject<HTMLElement | null>[] | undefined;
  onDismiss: () => void;
  shouldIgnoreTarget?: ((target: EventTarget) => boolean) | undefined;
}

/**
 * Press-and-release outside-click dismissal hook for popovers and menus.
 * Requires both primary-button press start and release outside all target refs
 * (and excludeRefs) on connected DOM nodes before invoking onDismiss.
 */
export function useOutsideClickDismiss({
  isOpen,
  refs,
  excludeRefs,
  onDismiss,
  shouldIgnoreTarget,
}: UseOutsideClickDismissOptions): void {
  const startedOutsideRef = useRef(false);
  const latestRef = useRef<{
    refs: readonly RefObject<HTMLElement | null>[];
    excludeRefs: readonly RefObject<HTMLElement | null>[] | undefined;
    onDismiss: () => void;
    shouldIgnoreTarget: ((target: EventTarget) => boolean) | undefined;
  }>({
    refs,
    excludeRefs,
    onDismiss,
    shouldIgnoreTarget,
  });

  useLayoutEffect(() => {
    latestRef.current = {
      refs,
      excludeRefs,
      onDismiss,
      shouldIgnoreTarget,
    };
  }, [refs, excludeRefs, onDismiss, shouldIgnoreTarget]);

  useLayoutEffect(() => {
    startedOutsideRef.current = false;
    if (!isOpen) return;

    const isInsideRefs = (target: Node): boolean => {
      for (const ref of latestRef.current.refs) {
        if (ref.current?.contains(target)) {
          return true;
        }
      }
      if (latestRef.current.excludeRefs) {
        for (const ref of latestRef.current.excludeRefs) {
          if (ref.current?.contains(target)) {
            return true;
          }
        }
      }
      return false;
    };

    const handlePressStart = (e: PointerEvent | MouseEvent): void => {
      if (e.button !== 0) {
        startedOutsideRef.current = false;
        return;
      }
      const target = e.target;
      if (!(target instanceof Node) || !target.isConnected) {
        startedOutsideRef.current = false;
        return;
      }
      if (isInsideRefs(target) || latestRef.current.shouldIgnoreTarget?.(target)) {
        startedOutsideRef.current = false;
        return;
      }
      startedOutsideRef.current = true;
    };

    const handlePressEnd = (e: PointerEvent | MouseEvent): void => {
      if (!startedOutsideRef.current) {
        return;
      }
      startedOutsideRef.current = false;
      if (e.button !== 0) {
        return;
      }
      const target = e.target;
      if (!(target instanceof Node) || !target.isConnected) {
        return;
      }
      if (isInsideRefs(target) || latestRef.current.shouldIgnoreTarget?.(target)) {
        return;
      }
      latestRef.current.onDismiss();
    };

    const handleReset = (): void => {
      startedOutsideRef.current = false;
    };

    document.addEventListener('pointerdown', handlePressStart, true);
    document.addEventListener('mousedown', handlePressStart, true);
    document.addEventListener('pointerup', handlePressEnd, true);
    document.addEventListener('mouseup', handlePressEnd, true);
    document.addEventListener('pointercancel', handleReset, true);
    window.addEventListener('blur', handleReset);

    return () => {
      startedOutsideRef.current = false;
      document.removeEventListener('pointerdown', handlePressStart, true);
      document.removeEventListener('mousedown', handlePressStart, true);
      document.removeEventListener('pointerup', handlePressEnd, true);
      document.removeEventListener('mouseup', handlePressEnd, true);
      document.removeEventListener('pointercancel', handleReset, true);
      window.removeEventListener('blur', handleReset);
    };
  }, [isOpen]);
}
