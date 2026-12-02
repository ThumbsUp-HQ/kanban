/**
 * Global Keyboard Shortcut Dispatcher (KB-P3-34, S6.4).
 * Single global listener with composing and input boundary guards.
 */

import { enqueueTelemetryEvent } from '../features/achievements/telemetryClient';

export interface ShortcutOptions {
  readonly allowInInputs?: boolean;
}

export type ShortcutHandler = (event: KeyboardEvent) => void;

interface RegisteredShortcut {
  readonly combo: string;
  readonly handler: ShortcutHandler;
  readonly allowInInputs: boolean;
}

const registry = new Set<RegisteredShortcut>();
let globalListenerAttached = false;

/**
 * Checks whether an element is an input, textarea, select, or contenteditable.
 */
export function isEditableElement(element: Element | null): boolean {
  if (!element || !(element instanceof HTMLElement)) {
    return false;
  }
  const tag = element.tagName.toUpperCase();
  if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') {
    return true;
  }
  if (
    element.isContentEditable ||
    element.contentEditable === 'true' ||
    element.getAttribute('contenteditable') === 'true'
  ) {
    return true;
  }
  return Boolean(
    element.closest(
      'input, textarea, select, [contenteditable="true"], .ProseMirror',
    ),
  );
}

export interface NavigatorWithUAData {
  readonly userAgentData?: { readonly platform?: string | undefined } | undefined;
  readonly platform?: string | undefined;
  readonly userAgent?: string | undefined;
}

const APPLE_PLATFORM_PATTERN = /Mac|iPhone|iPad|iPod/i;

/**
 * Detects whether the host platform uses Apple Cmd modifier conventions.
 * Checks `userAgentData.platform`, then `platform`, then `userAgent`.
 * Defaults to global `navigator` when available; returns `false` on SSR.
 */
export function isApplePlatform(nav?: NavigatorWithUAData | null): boolean {
  const targetNav: NavigatorWithUAData | undefined =
    nav !== undefined
      ? (nav ?? undefined)
      : typeof navigator !== 'undefined'
        ? navigator
        : undefined;
  if (!targetNav) {
    return false;
  }

  const uaDataPlatform = targetNav.userAgentData?.platform;
  const rawPlatform =
    (uaDataPlatform && uaDataPlatform.length > 0 ? uaDataPlatform : undefined) ??
    (targetNav.platform && targetNav.platform.length > 0 ? targetNav.platform : undefined) ??
    targetNav.userAgent ??
    '';

  return APPLE_PLATFORM_PATTERN.test(rawPlatform);
}

/**
 * Returns the host-appropriate primary search hotkey badge (`Cmd+K` on Apple, `Ctrl+K` otherwise).
 */
export function getModKeyLabel(nav?: NavigatorWithUAData | null): 'Cmd+K' | 'Ctrl+K' {
  return isApplePlatform(nav) ? 'Cmd+K' : 'Ctrl+K';
}

/**
 * Normalizes keyboard event to compare against combo string.
 */
export function matchesCombo(event: KeyboardEvent, combo: string): boolean {
  if (typeof event.key !== 'string' || event.key.length === 0) return false;
  const isMac = isApplePlatform();

  const parts = combo
    .split('+')
    .map((p) => p.trim().toLowerCase());

  let reqMod = false;
  let reqCtrl = false;
  let reqMeta = false;
  let reqShift = false;
  let reqAlt = false;
  let targetKey = '';

  for (const part of parts) {
    if (part === 'mod' || part === 'cmd/ctrl') {
      reqMod = true;
    } else if (part === 'ctrl' || part === 'control') {
      reqCtrl = true;
    } else if (part === 'cmd' || part === 'meta') {
      reqMeta = true;
    } else if (part === 'shift') {
      reqShift = true;
    } else if (part === 'alt') {
      reqAlt = true;
    } else {
      targetKey = part;
    }
  }

  if (reqMod) {
    const hasExpectedMod = isMac
      ? event.metaKey && !event.ctrlKey
      : event.ctrlKey && !event.metaKey;
    if (!hasExpectedMod) {
      return false;
    }
    if (reqAlt !== event.altKey || reqShift !== event.shiftKey) {
      return false;
    }
  } else {
    if (
      reqCtrl !== event.ctrlKey ||
      reqMeta !== event.metaKey ||
      reqAlt !== event.altKey
    ) {
      return false;
    }
    if (/^[a-z0-9]$/i.test(targetKey) && reqShift !== event.shiftKey) {
      return false;
    }
  }

  // Compare key
  const eventKey = event.key.toLowerCase();
  if (targetKey && eventKey !== targetKey) {
    return false;
  }

  return true;
}

function handleGlobalKeydown(event: KeyboardEvent): void {
  if (event.isComposing) {
    return;
  }

  const active = typeof document !== 'undefined' ? document.activeElement : null;
  const inInput = isEditableElement(active);

  for (const item of registry) {
    if (inInput && !item.allowInInputs) {
      continue;
    }
    if (matchesCombo(event, item.combo)) {
      item.handler(event);
      enqueueTelemetryEvent({
        event_kind: 'shortcut_used',
        shortcut_key: item.combo,
      });
      break;
    }
  }
}

function ensureListener(): void {
  if (!globalListenerAttached && typeof window !== 'undefined') {
    window.addEventListener('keydown', handleGlobalKeydown);
    globalListenerAttached = true;
  }
}

function teardownListenerIfEmpty(): void {
  if (registry.size === 0 && globalListenerAttached && typeof window !== 'undefined') {
    window.removeEventListener('keydown', handleGlobalKeydown);
    globalListenerAttached = false;
  }
}

/**
 * Registers a keyboard shortcut handler. Returns an unregister function.
 */
export function registerShortcut(
  combo: string,
  handler: ShortcutHandler,
  options?: ShortcutOptions,
): () => void {
  const item: RegisteredShortcut = {
    combo,
    handler,
    allowInInputs: options?.allowInInputs ?? false,
  };
  registry.add(item);
  ensureListener();

  return () => {
    registry.delete(item);
    teardownListenerIfEmpty();
  };
}
