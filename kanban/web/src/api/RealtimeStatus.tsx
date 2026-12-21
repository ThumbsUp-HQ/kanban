/**
 * Non-blocking realtime status chip and shared aria-live announcer (KB-P3-33).
 * Never steals focus, never overlays board input. Hidden while the connection is `open`.
 */

import { useContext, useEffect, useState } from 'react';
import { RealtimeContext, useRealtimeLiveState } from '../realtime/context';
import './RealtimeStatus.css';

export type RealtimeState = 'connecting' | 'open' | 'reconnecting' | 'sse-fallback' | 'closed';

const DISMISS_SSE_FALLBACK_KEY = 'kb_dismiss_sse_fallback_notice';

function isSseFallbackDismissed(): boolean {
  try {
    return (
      typeof window !== 'undefined' &&
      window.sessionStorage.getItem(DISMISS_SSE_FALLBACK_KEY) === '1'
    );
  } catch {
    return false;
  }
}

function persistSseFallbackDismissed(): void {
  try {
    if (typeof window !== 'undefined' && typeof window.sessionStorage !== 'undefined') {
      window.sessionStorage.setItem(DISMISS_SSE_FALLBACK_KEY, '1');
    }
  } catch {
    // Ignore restricted sessionStorage errors
  }
}

type AnnounceListener = (message: string) => void;
const announceListeners = new Set<AnnounceListener>();

/** Publishes a polite announcement to the shared live region. */
export function announce(message: string): void {
  for (const listener of announceListeners) {
    listener(message);
  }
}

export interface RealtimeStatusProps {
  state?: RealtimeState;
  reconnectScheduled?: boolean;
  diagnostic?: string | null;
}

const CHIP_ATTRS = { role: 'status', 'aria-live': 'polite' } as const;

/** Owns the elapsed counter so it restarts from zero on every (re)mount. */
function ReconnectingChip({ diagnostic }: { diagnostic?: string | null }) {
  const [seconds, setSeconds] = useState(0);

  useEffect(() => {
    const timer = setInterval(() => {
      setSeconds((prev) => prev + 1);
    }, 1000);
    return () => {
      clearInterval(timer);
    };
  }, []);

  return (
    <div
      className="realtime-status-chip"
      {...CHIP_ATTRS}
      data-state="reconnecting"
      title={diagnostic ?? undefined}
      data-diagnostic={diagnostic ?? undefined}
    >
      <span>Reconnecting...</span>
      {seconds > 0 && <span aria-hidden="true">{` ${String(seconds)}s`}</span>}
    </div>
  );
}

export function RealtimeStatus({
  state: propState,
  reconnectScheduled: propReconnectScheduled,
  diagnostic: propDiagnostic,
}: RealtimeStatusProps = {}) {
  const ctx = useContext(RealtimeContext);
  const liveState = useRealtimeLiveState();
  const rawState = propState ?? liveState;
  const reconnectScheduled =
    propReconnectScheduled ?? (propState === undefined ? (ctx?.reconnectScheduled ?? false) : false);
  const diagnostic = propDiagnostic !== undefined ? propDiagnostic : (ctx?.diagnostic ?? null);
  const state: RealtimeState =
    rawState === 'closed' && reconnectScheduled ? 'reconnecting' : rawState;
  const [announcement, setAnnouncement] = useState('');
  const [fallbackDismissed, setFallbackDismissed] = useState<boolean>(() =>
    isSseFallbackDismissed(),
  );

  useEffect(() => {
    const listener: AnnounceListener = (message) => {
      setAnnouncement(message);
    };
    announceListeners.add(listener);
    return () => {
      announceListeners.delete(listener);
    };
  }, []);

  const handleDismissFallback = (): void => {
    persistSseFallbackDismissed();
    setFallbackDismissed(true);
  };

  return (
    <>
      <div className="realtime-live-region" role="status" aria-live="polite">
        {announcement}
      </div>
      {state === 'reconnecting' && <ReconnectingChip diagnostic={diagnostic} />}
      {state === 'sse-fallback' && !fallbackDismissed && (
        <div
          className="realtime-status-chip"
          {...CHIP_ATTRS}
          data-state={state}
          title={diagnostic ?? undefined}
          data-diagnostic={diagnostic ?? undefined}
        >
          <span>Live updates via fallback channel</span>
          {diagnostic && (
            <span
              className="realtime-status-diagnostic"
              data-testid="realtime-status-diagnostic"
            >
              {` - ${diagnostic}`}
            </span>
          )}
          <button
            type="button"
            className="realtime-status-dismiss"
            aria-label="Dismiss fallback channel notice"
            data-testid="dismiss-sse-fallback-btn"
            onClick={handleDismissFallback}
          >
            <svg aria-hidden="true" width="14" height="14" viewBox="0 0 14 14" fill="none">
              <path
                d="M3.5 3.5L10.5 10.5M10.5 3.5L3.5 10.5"
                stroke="currentColor"
                strokeWidth="1.5"
                strokeLinecap="round"
              />
            </svg>
          </button>
        </div>
      )}
      {state === 'closed' && !reconnectScheduled && (
        <div className="realtime-status-chip" {...CHIP_ATTRS} data-state={state}>
          Offline - changes will sync when reconnected
        </div>
      )}
    </>
  );
}
