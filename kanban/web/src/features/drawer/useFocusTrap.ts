import { useEffect, useRef, type RefObject } from 'react';

const FOCUSABLE_SELECTOR = [
  'a[href]',
  'button',
  'textarea',
  'input',
  'select',
  'details > summary',
  '[tabindex]',
].join(', ');

const HEADER_CONTAINER_SELECTOR = [
  '[data-kb-dialog-header]',
  '.kb-modal-header',
  '.kb-drawer-header',
  '.kb-create-project-header',
  '.kb-create-workspace-header',
  '.quick-create-header',
  '.kb-save-view-header',
  '.auth-editor-header',
  '.kb-connect-oauth-header',
  '.kb-snippet-modal-header',
  '.kb-passkey-enroll-header',
  '.workflow-dialog-header',
  '.standalone-panel__header',
  '.kb-personal-settings-modal-header',
].join(', ');

export interface UseFocusTrapOptions {
  autoFocus?: boolean | undefined;
  initialFocusRef?: RefObject<HTMLElement | null> | undefined;
  restoreFocus?: boolean | undefined;
  onEscape?: (() => void) | undefined;
}

/**
 * Returns all currently keyboard-tabbable elements inside container in DOM order,
 * excluding disabled, hidden, inert, aria-hidden, tabindex=-1, and collapsed
 * <details:not([open])> children (keeping the owning <summary> focusable).
 */
export function getFocusableElements(container: HTMLElement): HTMLElement[] {
  const candidates = Array.from(
    container.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR),
  ).filter((el) => {
    if (
      el.hasAttribute('disabled') ||
      (el as { disabled?: boolean }).disabled === true ||
      el.closest('fieldset[disabled]') !== null ||
      (el.tagName === 'INPUT' && (el as HTMLInputElement).type === 'hidden') ||
      el.getAttribute('tabindex') === '-1' ||
      el.hasAttribute('hidden') ||
      el.closest('[hidden]') !== null ||
      el.hasAttribute('inert') ||
      el.closest('[inert]') !== null ||
      el.getAttribute('aria-hidden') === 'true' ||
      el.closest('[aria-hidden="true"]') !== null
    ) {
      return false;
    }

    let parentDetails = el.parentElement?.closest('details') ?? null;
    while (parentDetails) {
      if (!parentDetails.hasAttribute('open')) {
        const isDirectSummary = el.tagName === 'SUMMARY' && el.parentElement === parentDetails;
        if (!isDirectSummary) {
          return false;
        }
      }
      parentDetails = parentDetails.parentElement?.closest('details') ?? null;
    }

    return el.offsetParent !== null || el.getClientRects().length > 0 || el.tabIndex >= 0;
  });

  candidates.sort((a, b) => {
    if (a === b) return 0;
    const pos = a.compareDocumentPosition(b);
    if (pos & Node.DOCUMENT_POSITION_FOLLOWING) return -1;
    if (pos & Node.DOCUMENT_POSITION_PRECEDING) return 1;
    return 0;
  });

  return candidates;
}

function isHeaderControl(el: HTMLElement): boolean {
  if (
    el.classList.contains('kb-studio-doc-link') ||
    el.getAttribute('data-testid') === 'studio-doc-link' ||
    el.closest(HEADER_CONTAINER_SELECTOR) !== null
  ) {
    return true;
  }
  const ariaLabel = el.getAttribute('aria-label') ?? '';
  const text = el.textContent.trim();
  return /^close\b/i.test(ariaLabel) && (text === '✕' || text === '×' || text === 'x');
}

function resolveInitialFocusTarget(
  container: HTMLElement,
  initialFocusRef: RefObject<HTMLElement | null> | undefined,
): HTMLElement {
  if (initialFocusRef?.current && container.contains(initialFocusRef.current)) {
    return initialFocusRef.current;
  }
  const focusables = getFocusableElements(container);
  const firstBodyInput = focusables.find(
    (el) => !isHeaderControl(el) && el.matches('input, select, textarea'),
  );
  if (firstBodyInput) {
    return firstBodyInput;
  }
  const firstBodyControl = focusables.find((el) => !isHeaderControl(el));
  return firstBodyControl ?? focusables[0] ?? container;
}

function hasHigherLayerOverlay(
  container: HTMLElement | null,
  includePopovers: boolean,
): boolean {
  const helpEl = document.querySelector('.kb-help-drawer, .kb-help-drawer-backdrop');
  if (helpEl && (!container || (helpEl !== container && !helpEl.contains(container)))) {
    return true;
  }
  const webSudoEl = document.querySelector('.kb-websudo-modal-backdrop');
  if (webSudoEl && (!container || (webSudoEl !== container && !webSudoEl.contains(container)))) {
    return true;
  }
  if (includePopovers && document.querySelector('.field-help-hint-popover, .emoji-hint-popup')) {
    return true;
  }
  return false;
}

/**
 * Traps Tab and Shift+Tab navigation within containerRef when active,
 * enforces layered Escape ordering, and optionally manages initial/restored focus.
 */
export function useFocusTrap(
  active: boolean,
  containerRef: RefObject<HTMLElement | null>,
  options?: UseFocusTrapOptions,
): void {
  const autoFocus = options?.autoFocus ?? false;
  const restoreFocus = options?.restoreFocus ?? autoFocus;
  const initialFocusRef = options?.initialFocusRef;
  const onEscapeRef = useRef(options?.onEscape);
  useEffect(() => {
    onEscapeRef.current = options?.onEscape;
  });

  const openerRef = useRef<HTMLElement | null>(null);

  useEffect(() => {
    if (!active) {
      return;
    }
    const container = containerRef.current;
    if (!container) {
      return;
    }

    const activeEl = document.activeElement as HTMLElement | null;
    if (activeEl && activeEl !== document.body && !container.contains(activeEl)) {
      openerRef.current = activeEl;
    } else {
      openerRef.current = null;
    }

    if (autoFocus) {
      const target = resolveInitialFocusTarget(container, initialFocusRef);
      if (document.activeElement !== target && typeof target.focus === 'function') {
        target.focus();
      }
    }

    return () => {
      if (!restoreFocus) {
        return;
      }
      const opener = openerRef.current;
      openerRef.current = null;
      if (opener && opener.isConnected && typeof opener.focus === 'function') {
        opener.focus();
      }
    };
  }, [active, containerRef, autoFocus, restoreFocus, initialFocusRef]);

  useEffect(() => {
    if (!active) {
      return;
    }

    const handleKeyDown = (e: KeyboardEvent): void => {
      const container = containerRef.current;
      if (e.key === 'Escape') {
        if (hasHigherLayerOverlay(container, true)) {
          return;
        }
        if (e.defaultPrevented) {
          return;
        }
        if (onEscapeRef.current) {
          e.preventDefault();
          e.stopPropagation();
          onEscapeRef.current();
        }
        return;
      }

      if (e.key !== 'Tab') {
        return;
      }
      if (hasHigherLayerOverlay(container, false)) {
        return;
      }
      if (!container) {
        return;
      }
      const focusables = getFocusableElements(container);
      const first = focusables[0];
      const last = focusables[focusables.length - 1];

      if (!first || !last) {
        e.preventDefault();
        container.focus();
        return;
      }

      if (e.shiftKey) {
        if (document.activeElement === first || !container.contains(document.activeElement)) {
          e.preventDefault();
          last.focus();
        }
      } else {
        if (document.activeElement === last || !container.contains(document.activeElement)) {
          e.preventDefault();
          first.focus();
        }
      }
    };

    window.addEventListener('keydown', handleKeyDown);
    return () => {
      window.removeEventListener('keydown', handleKeyDown);
    };
  }, [active, containerRef]);
}
