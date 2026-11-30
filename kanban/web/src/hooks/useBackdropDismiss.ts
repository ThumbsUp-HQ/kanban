import { useCallback, useLayoutEffect, useRef } from 'react';
import type {
  MouseEvent as ReactMouseEvent,
  PointerEvent as ReactPointerEvent,
  RefObject,
} from 'react';

export type BackdropPressOrigin = 'idle' | 'backdrop' | 'non-backdrop';

export const TOP_LEVEL_OVERLAY_SELECTOR =
  '.kb-help-drawer, .kb-help-drawer-backdrop, .field-help-hint-popover, .emoji-hint-popup';

export function isTopLevelOverlayOpen(): boolean {
  return (
    typeof document !== 'undefined' &&
    document.querySelector(TOP_LEVEL_OVERLAY_SELECTOR) !== null
  );
}

export function isTargetInsideTopLevelOverlay(target: EventTarget): boolean {
  if (typeof document === 'undefined' || !(target instanceof Node)) {
    return false;
  }
  const selectors = [
    '.kb-help-drawer',
    '.kb-help-drawer-backdrop',
    '.field-help-hint-popover',
    '.emoji-hint-popup',
  ];
  return selectors.some((sel) => document.querySelector(sel)?.contains(target) ?? false);
}

export interface UseBackdropDismissOptions {
  enabled?: boolean | undefined;
  shouldDismiss?: (() => boolean) | undefined;
  backdropRef?: RefObject<HTMLElement | null> | undefined;
}

export interface UseBackdropDismissResult {
  ref: (el: HTMLElement | null) => void;
  onPointerDown: (e: ReactPointerEvent<HTMLElement>) => void;
  onMouseDown: (e: ReactMouseEvent<HTMLElement>) => void;
  onPointerUp: (e: ReactPointerEvent<HTMLElement>) => void;
  onMouseUp: (e: ReactMouseEvent<HTMLElement>) => void;
  onClick: (e: ReactMouseEvent<HTMLElement>) => void;
}

/**
 * 3-state press-and-release backdrop dismissal hook.
 * Prevents accidental modal/drawer dismissal when a pointer drag starts inside
 * dialog content (e.g. sloppy text selection) and releases over the backdrop,
 * or starts on the backdrop and releases inside the dialog.
 */
export function useBackdropDismiss(
  onDismiss: () => void,
  options?: UseBackdropDismissOptions,
): UseBackdropDismissResult {
  const enabled = options?.enabled !== false;
  const originRef = useRef<BackdropPressOrigin>('idle');
  const backdropElRef = useRef<HTMLElement | null>(null);
  const resetTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  const optionsRef = useRef<{
    enabled: boolean;
    onDismiss: () => void;
    shouldDismiss: (() => boolean) | undefined;
    backdropRef: RefObject<HTMLElement | null> | undefined;
  }>({
    enabled,
    onDismiss,
    shouldDismiss: options?.shouldDismiss,
    backdropRef: options?.backdropRef,
  });

  useLayoutEffect(() => {
    optionsRef.current = {
      enabled,
      onDismiss,
      shouldDismiss: options?.shouldDismiss,
      backdropRef: options?.backdropRef,
    };
  }, [enabled, onDismiss, options?.shouldDismiss, options?.backdropRef]);

  const clearPendingReset = useCallback(() => {
    if (resetTimerRef.current !== null) {
      clearTimeout(resetTimerRef.current);
      resetTimerRef.current = null;
    }
  }, []);

  const scheduleReset = useCallback(() => {
    clearPendingReset();
    // Defer reset past the synchronous pointerup/mouseup/click dispatch cycle so
    // clean clicks retain 'backdrop' and drags released without a backdrop click
    // never leave a sticky 'non-backdrop' state.
    resetTimerRef.current = setTimeout(() => {
      resetTimerRef.current = null;
      originRef.current = 'idle';
    }, 0);
  }, [clearPendingReset]);

  useLayoutEffect(() => {
    if (!enabled) {
      clearPendingReset();
      originRef.current = 'idle';
      return;
    }

    const getActiveBackdrop = (): HTMLElement | null =>
      optionsRef.current.backdropRef?.current ?? backdropElRef.current;

    const handleCapturePressStart = (e: PointerEvent | MouseEvent): void => {
      clearPendingReset();
      if (e.button !== 0) {
        originRef.current = 'non-backdrop';
        return;
      }
      const activeBackdrop = getActiveBackdrop();
      if (activeBackdrop && e.target === activeBackdrop) {
        originRef.current = 'backdrop';
      } else {
        originRef.current = 'non-backdrop';
      }
    };

    const handleCapturePressEnd = (e: PointerEvent | MouseEvent): void => {
      const activeBackdrop = getActiveBackdrop();
      if (e.button !== 0 || !activeBackdrop || e.target !== activeBackdrop) {
        originRef.current = 'non-backdrop';
      }
      scheduleReset();
    };

    const handleImmediateReset = (): void => {
      clearPendingReset();
      originRef.current = 'idle';
    };

    document.addEventListener('pointerdown', handleCapturePressStart, true);
    document.addEventListener('mousedown', handleCapturePressStart, true);
    document.addEventListener('pointerup', handleCapturePressEnd, true);
    document.addEventListener('mouseup', handleCapturePressEnd, true);
    document.addEventListener('pointercancel', handleImmediateReset, true);
    window.addEventListener('blur', handleImmediateReset);

    return () => {
      clearPendingReset();
      originRef.current = 'idle';
      document.removeEventListener('pointerdown', handleCapturePressStart, true);
      document.removeEventListener('mousedown', handleCapturePressStart, true);
      document.removeEventListener('pointerup', handleCapturePressEnd, true);
      document.removeEventListener('mouseup', handleCapturePressEnd, true);
      document.removeEventListener('pointercancel', handleImmediateReset, true);
      window.removeEventListener('blur', handleImmediateReset);
    };
  }, [enabled, clearPendingReset, scheduleReset]);

  const setBackdropEl = useCallback((el: HTMLElement | null) => {
    backdropElRef.current = el;
  }, []);

  const onPointerDown = useCallback(
    (e: ReactPointerEvent<HTMLElement>) => {
      if (!optionsRef.current.enabled) return;
      backdropElRef.current = e.currentTarget;
      clearPendingReset();
      if (e.button === 0 && e.target === e.currentTarget) {
        originRef.current = 'backdrop';
      } else {
        originRef.current = 'non-backdrop';
      }
    },
    [clearPendingReset],
  );

  const onMouseDown = useCallback(
    (e: ReactMouseEvent<HTMLElement>) => {
      if (!optionsRef.current.enabled) return;
      backdropElRef.current = e.currentTarget;
      clearPendingReset();
      if (e.button === 0 && e.target === e.currentTarget) {
        originRef.current = 'backdrop';
      } else {
        originRef.current = 'non-backdrop';
      }
    },
    [clearPendingReset],
  );

  const onPointerUp = useCallback(
    (e: ReactPointerEvent<HTMLElement>) => {
      if (!optionsRef.current.enabled) return;
      backdropElRef.current = e.currentTarget;
      if (e.button !== 0 || e.target !== e.currentTarget) {
        originRef.current = 'non-backdrop';
      }
      scheduleReset();
    },
    [scheduleReset],
  );

  const onMouseUp = useCallback(
    (e: ReactMouseEvent<HTMLElement>) => {
      if (!optionsRef.current.enabled) return;
      backdropElRef.current = e.currentTarget;
      if (e.button !== 0 || e.target !== e.currentTarget) {
        originRef.current = 'non-backdrop';
      }
      scheduleReset();
    },
    [scheduleReset],
  );

  const onClick = useCallback(
    (e: ReactMouseEvent<HTMLElement>) => {
      const { enabled: isEnabled, onDismiss: dismiss, shouldDismiss } = optionsRef.current;
      const origin = originRef.current;
      clearPendingReset();
      originRef.current = 'idle';

      if (!isEnabled) return;
      if (e.target !== e.currentTarget) return;
      if (e.button !== 0) return;

      const isValidOrigin =
        origin === 'backdrop' || (origin === 'idle' && e.detail === 0);
      if (!isValidOrigin) return;
      if (shouldDismiss && !shouldDismiss()) return;
      dismiss();
    },
    [clearPendingReset],
  );

  return {
    ref: setBackdropEl,
    onPointerDown,
    onMouseDown,
    onPointerUp,
    onMouseUp,
    onClick,
  };
}
