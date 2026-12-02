// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import { useSyncExternalStore } from 'react';

const STORAGE_KEY = 'kb.meatloaf.silentUnreadCount';

const listeners = new Set<() => void>();

function readCountFromStorage(): number {
  try {
    /* v8 ignore start */
    if (typeof window === 'undefined' || typeof window.sessionStorage === 'undefined') {
      return 0;
    }
    /* v8 ignore stop */
    const raw = window.sessionStorage.getItem(STORAGE_KEY);
    const parsed = raw !== null ? Number.parseInt(raw, 10) : 0;
    return Number.isFinite(parsed) && parsed > 0 ? parsed : 0;
    /* v8 ignore start */
  } catch {
    return 0;
  }
  /* v8 ignore stop */
}

let cachedCount = readCountFromStorage();

function persistCount(nextCount: number): void {
  cachedCount = Math.max(0, Math.floor(nextCount));
  try {
    if (typeof window !== 'undefined' && typeof window.sessionStorage !== 'undefined') {
      if (cachedCount === 0) {
        window.sessionStorage.removeItem(STORAGE_KEY);
      } else {
        window.sessionStorage.setItem(STORAGE_KEY, String(cachedCount));
      }
    }
  } catch {
    // Ignore sessionStorage restrictions in private browsing or test sandboxes
  }
  for (const listener of listeners) {
    listener();
  }
}

export function incrementSilentUnread(delta = 1): void {
  const safeDelta = Number.isFinite(delta) && delta > 0 ? Math.floor(delta) : 0;
  if (safeDelta === 0) {
    return;
  }
  persistCount(cachedCount + safeDelta);
}

export function clearSilentUnread(): void {
  if (cachedCount === 0) {
    return;
  }
  persistCount(0);
}

export function getSilentUnreadSnapshot(): number {
  return cachedCount;
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

export function useSilentAchievementUnreadCount(): number {
  return useSyncExternalStore(subscribe, getSilentUnreadSnapshot, () => 0);
}
