// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

/**
 * Scroll-to-end read completion observer hook (KAN-589).
 *
 * Attaches an `IntersectionObserver` to a bottom sentinel element and requires
 * active-tab (`document.visibilityState === 'visible'`) dwell time of
 * `Math.min(15000, Math.max(2000, wordCount * 120))` ms before queueing a
 * `full_read` telemetry event. Safely no-ops when `IntersectionObserver` is
 * unavailable (e.g. stripped jsdom/SSR).
 */

import { useEffect, useState } from 'react';
import { enqueueTelemetryEvent } from './telemetryClient';
import type { TelemetryObjectKind } from './telemetryTypes';

export const MIN_READ_DWELL_MS = 2000;
export const MAX_READ_DWELL_MS = 15000;
export const MS_PER_WORD = 120;

export interface UseReadCompletionObserverOptions {
  readonly objectId: string | null | undefined;
  readonly objectKind: TelemetryObjectKind;
  readonly contentRevision?: string | null | undefined;
  readonly wordCount: number;
  readonly enabled?: boolean | undefined;
}

/**
 * Computes required visible dwell time in milliseconds:
 * `Math.min(15000, Math.max(2000, wordCount * 120))`.
 */
export function computeReadDwellMs(wordCount: number): number {
  const safeWords = Number.isFinite(wordCount) && wordCount > 0 ? wordCount : 0;
  return Math.min(MAX_READ_DWELL_MS, Math.max(MIN_READ_DWELL_MS, Math.round(safeWords * MS_PER_WORD)));
}

/**
 * Counts whitespace-delimited words in markdown or plain text.
 */
export function countWords(text: string | null | undefined): number {
  if (!text) {
    return 0;
  }
  const trimmed = text.trim();
  if (trimmed.length === 0) {
    return 0;
  }
  return trimmed.split(/\s+/).length;
}

/**
 * Returns a callback ref to attach to a bottom sentinel element inside scrollable content.
 */
export function useReadCompletionObserver({
  objectId,
  objectKind,
  contentRevision,
  wordCount,
  enabled = true,
}: UseReadCompletionObserverOptions): (node: HTMLElement | null) => void {
  const [sentinelEl, setSentinelEl] = useState<HTMLElement | null>(null);
  const requiredDwellMs = computeReadDwellMs(wordCount);

  useEffect(() => {
    if (
      !enabled ||
      !objectId ||
      sentinelEl === null ||
      typeof IntersectionObserver !== 'function'
    ) {
      return undefined;
    }

    let disposed = false;
    let hasCompleted = false;
    let isIntersecting = false;
    let accumulatedDwellMs = 0;
    let activeSegmentStartedAt: number | null = null;
    let dwellTimer: ReturnType<typeof setTimeout> | null = null;

    /* v8 ignore start */
    const isTabVisible = (): boolean =>
      typeof document === 'undefined' || document.visibilityState === 'visible';
    /* v8 ignore stop */

    const clearDwellTimer = (): void => {
      if (dwellTimer !== null) {
        clearTimeout(dwellTimer);
        dwellTimer = null;
      }
    };

    const pauseDwell = (): void => {
      clearDwellTimer();
      if (activeSegmentStartedAt !== null) {
        accumulatedDwellMs += Math.max(0, Date.now() - activeSegmentStartedAt);
        activeSegmentStartedAt = null;
      }
    };

    const completeRead = (): void => {
      /* v8 ignore next 3 */
      if (disposed || hasCompleted) {
        return;
      }
      hasCompleted = true;
      clearDwellTimer();
      const totalDwell =
        activeSegmentStartedAt !== null
          ? accumulatedDwellMs + Math.max(0, Date.now() - activeSegmentStartedAt)
          : accumulatedDwellMs;
      activeSegmentStartedAt = null;

      enqueueTelemetryEvent({
        event_kind: 'full_read',
        object_id: objectId,
        object_kind: objectKind,
        ...(contentRevision ? { content_revision: contentRevision } : {}),
        dwell_ms: Math.max(requiredDwellMs, Math.round(totalDwell)),
      });

      observer.disconnect();
      document.removeEventListener('visibilitychange', syncDwellState);
    };

    const syncDwellState = (): void => {
      /* v8 ignore next 3 */
      if (disposed || hasCompleted) {
        return;
      }
      if (isIntersecting && isTabVisible()) {
        if (activeSegmentStartedAt === null) {
          activeSegmentStartedAt = Date.now();
          const remainingMs = Math.max(0, requiredDwellMs - accumulatedDwellMs);
          if (remainingMs === 0) {
            completeRead();
            return;
          }
          clearDwellTimer();
          dwellTimer = setTimeout(() => {
            completeRead();
          }, remainingMs);
        }
      } else {
        pauseDwell();
      }
    };

    const observer = new IntersectionObserver((entries) => {
      if (disposed || hasCompleted) {
        return;
      }
      isIntersecting = entries.some((entry) => entry.isIntersecting);
      syncDwellState();
    });

    observer.observe(sentinelEl);
    document.addEventListener('visibilitychange', syncDwellState);

    return () => {
      disposed = true;
      clearDwellTimer();
      observer.disconnect();
      document.removeEventListener('visibilitychange', syncDwellState);
    };
  }, [sentinelEl, objectId, objectKind, contentRevision, requiredDwellMs, enabled]);

  return setSentinelEl;
}
