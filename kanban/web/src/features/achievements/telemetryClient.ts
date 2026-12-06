// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

/**
 * Batched achievement telemetry client (KAN-589).
 *
 * Contract:
 * - Queues up to 20 events per batch and flushes every 3000ms or on `visibilitychange` (hidden).
 * - Posts `{ events }` to `POST /api/v1/telemetry/metrics` with same-origin credentials and CSRF header.
 * - Silently catches network/HTTP failures so telemetry never surfaces UI errors.
 * - Deduplicates `full_read` events per session by `object_id + content_revision`.
 */

import { getCsrfToken } from '../../api/client';
import type { TelemetryEventPayload } from './telemetryTypes';

export const TELEMETRY_ENDPOINT = '/api/v1/telemetry/metrics';
export const TELEMETRY_MAX_BATCH_SIZE = 20;
export const TELEMETRY_FLUSH_INTERVAL_MS = 3000;

let eventQueue: TelemetryEventPayload[] = [];
const readDedupSet = new Set<string>();
let flushTimer: ReturnType<typeof setTimeout> | null = null;
let visibilityListenerAttached = false;
let activeFlushPromise: Promise<void> | null = null;

function buildReadDedupKey(event: TelemetryEventPayload): string | null {
  if (
    event.event_kind !== 'full_read' ||
    typeof event.object_id !== 'string' ||
    event.object_id.length === 0
  ) {
    return null;
  }
  return `${event.object_id}::${event.content_revision ?? ''}`;
}

function clearFlushTimer(): void {
  if (flushTimer !== null) {
    clearTimeout(flushTimer);
    flushTimer = null;
  }
}

function handleVisibilityChange(): void {
  if (typeof document !== 'undefined' && document.visibilityState === 'hidden' && eventQueue.length > 0) {
    void flushTelemetryQueue();
  }
}

function ensureVisibilityListener(): void {
  if (visibilityListenerAttached || typeof document === 'undefined') {
    return;
  }
  document.addEventListener('visibilitychange', handleVisibilityChange);
  visibilityListenerAttached = true;
}

function readSafeCsrfToken(): string | null {
  try {
    if (typeof getCsrfToken === 'function') {
      const token = getCsrfToken();
      if (token !== null && token.length > 0) {
        return token;
      }
    }
  } catch {
    // Partial vi.mock('../api/client') in test suites may omit getCsrfToken
  }
  if (typeof document !== 'undefined') {
    const match = /(?:^|;\s*)(?:__Host-kb_csrf|kb_csrf)=([^;]+)/.exec(document.cookie);
    if (match?.[1]) {
      try {
        return decodeURIComponent(match[1]);
      } catch {
        return match[1];
      }
    }
  }
  return null;
}

/**
 * Flushes all currently queued telemetry events in chunks of at most 20.
 * Never throws; network and response failures are silently absorbed.
 */
export async function flushTelemetryQueue(): Promise<void> {
  clearFlushTimer();
  if (eventQueue.length === 0) {
    return;
  }

  if (activeFlushPromise !== null) {
    await activeFlushPromise;
    if (eventQueue.length === 0) {
      return;
    }
  }

  const runFlush = async (): Promise<void> => {
    while (eventQueue.length > 0) {
      const batch = eventQueue.splice(0, TELEMETRY_MAX_BATCH_SIZE);
      if (typeof fetch !== 'function') {
        continue;
      }
      try {
        const headers: Record<string, string> = {
          'Content-Type': 'application/json',
          Accept: 'application/json',
        };
        const csrf = readSafeCsrfToken();
        if (csrf !== null && csrf.length > 0) {
          headers['X-CSRF-Token'] = csrf;
        }
        await fetch(TELEMETRY_ENDPOINT, {
          method: 'POST',
          headers,
          credentials: 'same-origin',
          body: JSON.stringify({ events: batch }),
          keepalive: true,
        });
      } catch {
        // Silent catch so telemetry beacons never disturb user workflows
      }
    }
  };

  activeFlushPromise = runFlush().finally(() => {
    activeFlushPromise = null;
  });
  await activeFlushPromise;
}

/**
 * Enqueues a telemetry event into the batched client queue.
 */
export function enqueueTelemetryEvent(event: TelemetryEventPayload): void {
  if (
    typeof window !== 'undefined' &&
    (window.location.pathname === '/share' || window.location.pathname.startsWith('/share/'))
  ) {
    return;
  }
  const dedupKey = buildReadDedupKey(event);
  if (dedupKey !== null) {
    if (readDedupSet.has(dedupKey)) {
      return;
    }
    readDedupSet.add(dedupKey);
  }

  ensureVisibilityListener();
  eventQueue.push(event);

  if (eventQueue.length >= TELEMETRY_MAX_BATCH_SIZE) {
    clearFlushTimer();
    void flushTelemetryQueue();
    return;
  }

  flushTimer ??= setTimeout(() => {
    flushTimer = null;
    void flushTelemetryQueue();
  }, TELEMETRY_FLUSH_INTERVAL_MS);
}

/**
 * Testability helper: resets queue, session dedup set, timers, and listeners.
 */
export function resetTelemetryClientForTesting(): void {
  clearFlushTimer();
  eventQueue = [];
  readDedupSet.clear();
  activeFlushPromise = null;
  if (visibilityListenerAttached && typeof document !== 'undefined') {
    document.removeEventListener('visibilitychange', handleVisibilityChange);
    visibilityListenerAttached = false;
  }
}

/**
 * Testability helper: returns the number of pending events in the queue.
 */
export function getTelemetryQueueLengthForTesting(): number {
  return eventQueue.length;
}
