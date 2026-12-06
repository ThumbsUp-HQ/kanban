// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import React, {
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type JSX,
} from 'react';
import { defaultHintController, type HintController } from '../emoji/hintTiming';
import { HintPortal } from '../emoji/HintPortal';
import { positionHint } from '../emoji/positionHint';
import { useOptionalShellPanels } from '../../app/shellPanels';
import { ExampleSnippet } from '../ui/ExampleSnippet';
import type { DocSectionHref } from '../../features/docs-center/docsService';
import './FieldHelpHint.css';

function isSafeDocHref(href: string | undefined): href is string {
  if (!href) return false;
  const trimmed = href.trim();
  if (trimmed.startsWith('/')) {
    return !trimmed.startsWith('//') && !trimmed.startsWith('/\\');
  }
  return trimmed.startsWith('https://');
}

export interface FieldHelpValueItem {
  label: string;
  description: string;
}

export interface FieldHelpHintProps {
  title?: string;
  fieldKey?: string;
  summary: string;
  validValues?: (FieldHelpValueItem | string)[] | Record<string, string>;
  defaultValue?: string;
  example?: string;
  caution?: string;
  docHref: DocSectionHref;
  testId?: string;
  ariaLabel?: string;
  controller?: HintController | undefined;
  tabbable?: boolean | undefined;
  forControlId?: string | undefined;
}

/**
 * Accessible (?) FieldHelpHint Popover component (KAN-15, KB-P3-AUDIT-09, KAN-560).
 * Defaults to tabbable={false} (tabIndex=-1) so Tab/Shift+Tab flows uninterrupted
 * from input to input. Supports optional forControlId for sr-only aria-describedby
 * and F1 / Alt+/ on-demand keyboard toggle, plus 180ms hover and click/tap.
 */
export function FieldHelpHint({
  title,
  summary,
  validValues,
  defaultValue,
  example,
  caution,
  docHref,
  testId,
  ariaLabel,
  controller,
  tabbable = false,
  forControlId,
}: FieldHelpHintProps): JSX.Element {
  const ctrl = controller ?? defaultHintController;
  const shellPanels = useOptionalShellPanels();

  const rawId = useId();
  const sanitizedId = rawId.replace(/[^a-zA-Z0-9_-]/g, '');
  const popupId = `kb-field-help-popup-${sanitizedId}`;
  const triggerId = `kb-field-help-trigger-${sanitizedId}`;
  const srDescriptionId = `kb-field-help-sr-${sanitizedId}`;

  const triggerRef = useRef<HTMLButtonElement | null>(null);
  const popupRef = useRef<HTMLDivElement | null>(null);
  const isPointerDownRef = useRef(false);
  const isTouchRef = useRef(false);
  const suppressNextFocusRef = useRef(false);

  const prevActivePanelRef = useRef(shellPanels?.activePanel);
  useEffect(() => {
    if (prevActivePanelRef.current?.id === 'help' && !shellPanels?.activePanel) {
      suppressNextFocusRef.current = true;
    }
    prevActivePanelRef.current = shellPanels?.activePanel;
  }, [shellPanels?.activePanel]);

  const [hintState, setHintState] = useState(() => ctrl.getState());

  useLayoutEffect(() => {
    return ctrl.subscribe(setHintState);
  }, [ctrl]);

  const isOpen = hintState.openId === popupId;

  // Restore focus if dismissed via Escape
  useEffect(() => {
    if (hintState.restoreFocusId !== popupId) {
      return;
    }
    if (forControlId) {
      const controlEl = document.getElementById(forControlId);
      if (controlEl && document.activeElement !== controlEl) {
        controlEl.focus();
      }
      return;
    }
    if (
      triggerRef.current &&
      document.activeElement !== triggerRef.current
    ) {
      suppressNextFocusRef.current = true;
      triggerRef.current.focus();
    }
  }, [hintState.restoreFocusId, popupId, forControlId]);

  // Link sr-only description and F1 / Alt+/ keyboard toggle when forControlId is provided
  useEffect(() => {
    if (!forControlId || typeof document === 'undefined') {
      return;
    }
    const controlEl = document.getElementById(forControlId);
    if (!controlEl) {
      return;
    }

    const ensureDescribedBy = (): void => {
      const current = controlEl.getAttribute('aria-describedby') ?? '';
      const tokens = current.split(/\s+/).filter(Boolean);
      if (!tokens.includes(srDescriptionId)) {
        tokens.push(srDescriptionId);
        controlEl.setAttribute('aria-describedby', tokens.join(' '));
      }
    };

    ensureDescribedBy();

    const observer =
      typeof MutationObserver !== 'undefined'
        ? new MutationObserver(() => {
            ensureDescribedBy();
          })
        : null;
    observer?.observe(controlEl, {
      attributes: true,
      attributeFilter: ['aria-describedby'],
    });

    const handleControlKeyDown = (e: KeyboardEvent): void => {
      const isHelpHotkey =
        e.key === 'F1' || (e.altKey && (e.key === '/' || e.code === 'Slash'));
      if (isHelpHotkey) {
        e.preventDefault();
        e.stopPropagation();
        ctrl.tap(popupId);
      }
    };

    const handleControlBlur = (e: FocusEvent): void => {
      const nextTarget = e.relatedTarget as Node | null;
      if (
        nextTarget &&
        (popupRef.current?.contains(nextTarget) || triggerRef.current?.contains(nextTarget))
      ) {
        return;
      }
      if (ctrl.getState().openId === popupId) {
        ctrl.close(popupId);
      }
    };

    controlEl.addEventListener('keydown', handleControlKeyDown);
    controlEl.addEventListener('blur', handleControlBlur);

    return () => {
      observer?.disconnect();
      controlEl.removeEventListener('keydown', handleControlKeyDown);
      controlEl.removeEventListener('blur', handleControlBlur);
      const current = controlEl.getAttribute('aria-describedby') ?? '';
      const remaining = current
        .split(/\s+/)
        .filter((token) => Boolean(token) && token !== srDescriptionId);
      if (remaining.length > 0) {
        controlEl.setAttribute('aria-describedby', remaining.join(' '));
      } else {
        controlEl.removeAttribute('aria-describedby');
      }
    };
  }, [forControlId, srDescriptionId, ctrl, popupId]);

  // Shared Escape dismissal restoring focus to forControlId or trigger
  const dismissOnEscape = React.useCallback(
    (e: KeyboardEvent): void => {
      e.preventDefault();
      e.stopPropagation();
      e.stopImmediatePropagation();
      if (forControlId) {
        ctrl.close(popupId);
        const controlEl = document.getElementById(forControlId);
        if (controlEl && typeof controlEl.focus === 'function') {
          controlEl.focus();
        }
      } else {
        ctrl.escape();
      }
    },
    [ctrl, popupId, forControlId],
  );

  // Layered Escape: close popover first and restore focus to forControlId or trigger
  useEffect(() => {
    if (!isOpen) {
      return;
    }

    const handleDocumentEscape = (e: KeyboardEvent): void => {
      if (e.key === 'Escape') {
        dismissOnEscape(e);
      }
    };

    window.addEventListener('keydown', handleDocumentEscape, true);
    return () => {
      window.removeEventListener('keydown', handleDocumentEscape, true);
    };
  }, [isOpen, dismissOnEscape]);

  // Position popup via CSSOM without inline style JSX props (strict CSP style-src 'self')
  useLayoutEffect(() => {
    if (!isOpen) {
      return;
    }

    const updatePosition = (): void => {
      const triggerEl = triggerRef.current;
      const popupEl = popupRef.current;
      /* v8 ignore next 3 */
      if (!triggerEl || !popupEl) {
        return;
      }

      const triggerRect = triggerEl.getBoundingClientRect();
      const popupRect = popupEl.getBoundingClientRect();
      const viewport = {
        width: window.innerWidth,
        height: window.innerHeight,
      };

      const pos = positionHint(
        triggerRect,
        { width: popupRect.width, height: popupRect.height },
        viewport,
      );

      popupEl.style.top = `${String(pos.top)}px`;
      popupEl.style.left = `${String(pos.left)}px`;
      popupEl.dataset.placement = pos.placement;
    };

    updatePosition();

    window.addEventListener('resize', updatePosition, { passive: true });
    window.addEventListener('scroll', updatePosition, { capture: true, passive: true });

    return () => {
      window.removeEventListener('resize', updatePosition);
      window.removeEventListener('scroll', updatePosition, { capture: true });
    };
  }, [isOpen]);

  // Close when clicking/tapping outside
  useEffect(() => {
    if (!isOpen) {
      return;
    }

    const handlePointerDownOutside = (e: PointerEvent): void => {
      const target = e.target as Node | null;
      if (
        !target ||
        triggerRef.current?.contains(target) ||
        popupRef.current?.contains(target)
      ) {
        return;
      }
      ctrl.close(popupId);
    };

    window.addEventListener('pointerdown', handlePointerDownOutside);
    return () => {
      window.removeEventListener('pointerdown', handlePointerDownOutside);
    };
  }, [isOpen, ctrl, popupId]);

  const handlePointerDown = (e: React.PointerEvent<HTMLButtonElement>): void => {
    isPointerDownRef.current = true;
    isTouchRef.current = e.pointerType === 'touch';
  };

  const handlePointerEnter = (): void => {
    if (!isTouchRef.current) {
      ctrl.pointerEnterTrigger(popupId);
    }
  };

  const handlePointerLeave = (): void => {
    if (!isTouchRef.current) {
      ctrl.pointerLeaveTrigger(popupId);
    }
  };

  const handleFocus = (): void => {
    if (triggerRef.current?.getAttribute('data-kb-suppress-focus') === 'true') {
      triggerRef.current.removeAttribute('data-kb-suppress-focus');
      suppressNextFocusRef.current = false;
      return;
    }
    if (suppressNextFocusRef.current) {
      suppressNextFocusRef.current = false;
      return;
    }
    if (!tabbable) {
      return;
    }
    if (!isPointerDownRef.current) {
      ctrl.focus(popupId);
    }
  };

  const handleBlur = (e: React.FocusEvent): void => {
    isPointerDownRef.current = false;
    if (isTouchRef.current) {
      return;
    }
    const nextTarget = e.relatedTarget as Node | null;
    if (nextTarget && popupRef.current?.contains(nextTarget)) {
      return;
    }
    ctrl.blur(popupId);
  };

  const handleClick = (): void => {
    isPointerDownRef.current = false;
    if (isTouchRef.current) {
      if (!isOpen) {
        ctrl.focus(popupId);
      } else {
        ctrl.close(popupId);
      }
    } else {
      ctrl.tap(popupId);
    }
  };

  const handleKeyDown = (e: React.KeyboardEvent<HTMLButtonElement>): void => {
    if (e.key === 'Tab' && isOpen) {
      ctrl.close(popupId);
    }
  };

  const handlePopupPointerDown = (e: React.PointerEvent<HTMLDivElement>): void => {
    if (e.pointerType === 'touch') {
      isTouchRef.current = true;
    }
  };

  const handlePopupPointerEnter = (): void => {
    ctrl.pointerEnterPopup(popupId);
  };

  const handlePopupPointerLeave = (): void => {
    ctrl.pointerLeavePopup(popupId);
  };

  const handlePopupBlur = (e: React.FocusEvent): void => {
    if (isTouchRef.current) {
      return;
    }
    const nextTarget = e.relatedTarget as Node | null;
    if (
      nextTarget &&
      (popupRef.current?.contains(nextTarget) ||
        triggerRef.current?.contains(nextTarget) ||
        (forControlId && document.getElementById(forControlId)?.contains(nextTarget)))
    ) {
      return;
    }
    ctrl.blur(popupId);
  };

  const handlePopupKeyDown = (e: React.KeyboardEvent<HTMLDivElement>): void => {
    if (e.key === 'Tab') {
      ctrl.close(popupId);
    }
  };

  const isStringList =
    Array.isArray(validValues) && validValues.every((v) => typeof v === 'string');

  const safeDocHref = isSafeDocHref(docHref) ? docHref.trim() : undefined;

  // Normalize validValues into array
  const normalizedValues: FieldHelpValueItem[] = React.useMemo(() => {
    if (!validValues) return [];
    if (Array.isArray(validValues)) {
      return validValues.map((v) =>
        typeof v === 'string' ? { label: v, description: '' } : v,
      );
    }
    return Object.entries(validValues).map(([label, description]) => ({
      label,
      description,
    }));
  }, [validValues]);

  const handleDocLinkClick = (e: React.MouseEvent<HTMLAnchorElement>): void => {
    if (shellPanels && safeDocHref) {
      e.preventDefault();
      suppressNextFocusRef.current = true;
      triggerRef.current?.setAttribute('data-kb-suppress-focus', 'true');
      triggerRef.current?.focus();
      suppressNextFocusRef.current = true;
      ctrl.close(popupId);
      shellPanels.openPanel('help', { href: safeDocHref, title });
    }
  };

  const effectiveAriaLabel = ariaLabel ?? (title ? `Help for ${title}` : 'Help information');
  const srDescriptionText = forControlId
    ? `${title ? `${title}: ` : ''}${summary}${defaultValue ? ` Default: ${defaultValue}.` : ''} Press F1 or Alt+/ for detailed help.`
    : '';

  return (
    <>
      {forControlId && (
        <span id={srDescriptionId} className="sr-only">
          {srDescriptionText}
        </span>
      )}
      <button
        ref={triggerRef}
        type="button"
        id={triggerId}
        tabIndex={tabbable ? 0 : -1}
        className="field-help-hint"
        data-testid={testId}
        aria-label={effectiveAriaLabel}
        aria-describedby={isOpen ? popupId : undefined}
        aria-expanded={isOpen}
        aria-controls={isOpen ? popupId : undefined}
        onPointerDown={handlePointerDown}
        onPointerEnter={handlePointerEnter}
        onPointerLeave={handlePointerLeave}
        onFocus={handleFocus}
        onBlur={handleBlur}
        onClick={handleClick}
        onKeyDown={handleKeyDown}
      >
        <span aria-hidden="true" className="field-help-hint-icon">
          ?
        </span>
      </button>

      {isOpen && (
        <HintPortal>
          <div
            ref={popupRef}
            id={popupId}
            className="field-help-hint-popover"
            role="region"
            aria-label={title ?? effectiveAriaLabel}
            data-testid={testId ? `${testId}-popover` : 'field-help-hint-popover'}
            onPointerDown={handlePopupPointerDown}
            onPointerEnter={handlePopupPointerEnter}
            onPointerLeave={handlePopupPointerLeave}
            onBlur={handlePopupBlur}
            onKeyDown={handlePopupKeyDown}
          >
            <div className="field-help-hint-header">
              <strong className="field-help-hint-title">{title}</strong>
            </div>

            <div className="field-help-hint-summary">{summary}</div>

            {defaultValue && (
              <div
                className="field-help-hint-default"
                data-testid={testId ? `${testId}-default` : 'field-help-default-value'}
              >
                <span className="field-help-hint-subhead">Default:</span>
                <code className="field-help-hint-code">{defaultValue}</code>
              </div>
            )}

            {normalizedValues.length > 0 && (
              <div className="field-help-hint-values">
                <span className="field-help-hint-subhead">Valid Values:</span>
                {isStringList ? (
                  <ul className="field-help-hint-ul">
                    {normalizedValues.map((v, i) => (
                      <li key={v.label || String(i)}>{v.label}</li>
                    ))}
                  </ul>
                ) : (
                  <dl className="field-help-hint-dl">
                    {normalizedValues.map((v, i) => (
                      <React.Fragment key={v.label || String(i)}>
                        <dt className="field-help-hint-dt">{v.label}</dt>
                        <dd className="field-help-hint-dd">{v.description}</dd>
                      </React.Fragment>
                    ))}
                  </dl>
                )}
              </div>
            )}

            {example && (
              <div className="field-help-hint-example">
                <span className="field-help-hint-subhead">Example:</span>
                <ExampleSnippet value={example} />
              </div>
            )}

            {caution && (
              <div className="field-help-hint-caution">
                <span className="field-help-hint-caution-icon" aria-hidden="true">
                  ⚠️
                </span>
                <span className="field-help-hint-caution-text">{caution}</span>
              </div>
            )}

            {safeDocHref && (
              <div className="field-help-hint-footer">
                <a
                  className="field-help-hint-link"
                  href={safeDocHref}
                  target="_blank"
                  rel="noopener noreferrer"
                  data-testid={testId ? `${testId}-doc-link` : 'field-help-doc-link'}
                  onClick={handleDocLinkClick}
                >
                  More info -&gt;
                </a>
              </div>
            )}
          </div>
        </HintPortal>
      )}
    </>
  );
}
