// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

/**
 * Non-intrusive bottom-right Meatloaf achievement micro-toast host (KAN-589).
 *
 * Subscribes to `notifications:self` for `notification.achievement_unlocked`,
 * invalidates `['myAchievements']`, suppresses popups when `silent === true`,
 * coalesces >= 2 unlocks arriving within 2.5s, and auto-dismisses after 5.5s
 * (pausing on hover/focus). Zero inline style attributes (CSP style-src 'self').
 */

import React, {
  useCallback,
  useContext,
  useEffect,
  useRef,
  useState,
  type JSX,
} from 'react';
import { QueryClientContext } from '@tanstack/react-query';
import { useInRouterContext, useNavigate } from 'react-router';
import { useRealtimeSubscription } from '../../realtime';
import type { RealtimeEvent } from '../../api/realtime';
import {
  isAchievementUnlockedPayload,
  type AchievementRarity,
  type AchievementUnlockedPayload,
} from './telemetryTypes';
import { incrementSilentUnread } from './silentUnreadStore';
import './AchievementToastHost.css';

export const TOAST_AUTO_DISMISS_MS = 5500;
export const TOAST_BURST_COALESCE_MS = 2500;
const FALLBACK_ICON_PATH = '/assets/meatloaf/01-first-kanban-thrill.webp';

const RARITY_RANK: Readonly<Record<AchievementRarity, number>> = {
  common: 1,
  silver: 2,
  gold: 3,
  epic: 4,
  legendary: 5,
};

function sanitizeIconPath(rawPath: string): string {
  const trimmed = rawPath.trim();
  if (trimmed.startsWith('/') && !trimmed.startsWith('//') && !trimmed.includes('\\')) {
    return trimmed;
  }
  return FALLBACK_ICON_PATH;
}

function pickHigherRarity(a: AchievementRarity, b: AchievementRarity): AchievementRarity {
  return RARITY_RANK[b] > RARITY_RANK[a] ? b : a;
}

interface ToastState {
  readonly items: readonly AchievementUnlockedPayload[];
  readonly highestRarity: AchievementRarity;
  readonly latestIconPath: string;
}

interface AchievementToastHostInnerProps {
  readonly onNavigateTo: (targetPath: string) => void;
}

function AchievementToastHostInner({
  onNavigateTo,
}: AchievementToastHostInnerProps): JSX.Element | null {
  const queryClient = useContext(QueryClientContext);
  const [toast, setToast] = useState<ToastState | null>(null);

  const dismissTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const burstTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const burstActiveRef = useRef<boolean>(false);
  const remainingDismissMsRef = useRef<number>(TOAST_AUTO_DISMISS_MS);
  const dismissStartedAtRef = useRef<number | null>(null);
  const isPausedRef = useRef<boolean>(false);

  const clearDismissTimer = useCallback((): void => {
    if (dismissTimerRef.current !== null) {
      clearTimeout(dismissTimerRef.current);
      dismissTimerRef.current = null;
    }
    dismissStartedAtRef.current = null;
  }, []);

  const clearBurstTimer = useCallback((): void => {
    if (burstTimerRef.current !== null) {
      clearTimeout(burstTimerRef.current);
      burstTimerRef.current = null;
    }
    burstActiveRef.current = false;
  }, []);

  const dismissToast = useCallback((): void => {
    clearDismissTimer();
    clearBurstTimer();
    remainingDismissMsRef.current = TOAST_AUTO_DISMISS_MS;
    isPausedRef.current = false;
    setToast(null);
  }, [clearBurstTimer, clearDismissTimer]);

  const scheduleDismiss = useCallback(
    (delayMs: number): void => {
      clearDismissTimer();
      const boundedDelay = Math.max(0, delayMs);
      remainingDismissMsRef.current = boundedDelay;
      if (isPausedRef.current) {
        return;
      }
      dismissStartedAtRef.current = Date.now();
      dismissTimerRef.current = setTimeout(() => {
        dismissToast();
      }, boundedDelay);
    },
    [clearDismissTimer, dismissToast],
  );

  const restartBurstWindow = useCallback((): void => {
    clearBurstTimer();
    burstActiveRef.current = true;
    burstTimerRef.current = setTimeout(() => {
      burstActiveRef.current = false;
      burstTimerRef.current = null;
    }, TOAST_BURST_COALESCE_MS);
  }, [clearBurstTimer]);

  useEffect(() => {
    return () => {
      clearDismissTimer();
      clearBurstTimer();
    };
  }, [clearBurstTimer, clearDismissTimer]);

  const handleRealtimeEvent = useCallback(
    (event: RealtimeEvent): void => {
      const rawTopic = (event as unknown as { topic?: unknown }).topic;
      const eventTopic =
        event.type.length > 0
          ? event.type
          : typeof rawTopic === 'string'
            ? rawTopic
            : '';
      if (eventTopic !== 'notification.achievement_unlocked') {
        return;
      }
      if (!isAchievementUnlockedPayload(event.payload)) {
        return;
      }

      const payload = event.payload;

      if (queryClient) {
        void queryClient.invalidateQueries({ queryKey: ['myAchievements'] });
      }

      if (payload.silent) {
        incrementSilentUnread();
        return;
      }

      const safeIcon = sanitizeIconPath(payload.icon_asset_path);
      const shouldCoalesce = burstActiveRef.current;

      setToast((prev) => {
        if (shouldCoalesce && prev !== null) {
          const alreadyIncluded = prev.items.some(
            (existing) => existing.achievement_id === payload.achievement_id,
          );
          const nextItems = alreadyIncluded ? prev.items : [...prev.items, payload];
          return {
            items: nextItems,
            highestRarity: pickHigherRarity(prev.highestRarity, payload.rarity),
            latestIconPath: safeIcon,
          };
        }
        return {
          items: [payload],
          highestRarity: payload.rarity,
          latestIconPath: safeIcon,
        };
      });

      restartBurstWindow();
      scheduleDismiss(TOAST_AUTO_DISMISS_MS);
    },
    [queryClient, restartBurstWindow, scheduleDismiss],
  );

  useRealtimeSubscription('notifications:self', handleRealtimeEvent);

  const handlePause = useCallback((): void => {
    if (isPausedRef.current) {
      return;
    }
    isPausedRef.current = true;
    if (dismissStartedAtRef.current !== null) {
      const elapsed = Math.max(0, Date.now() - dismissStartedAtRef.current);
      remainingDismissMsRef.current = Math.max(0, remainingDismissMsRef.current - elapsed);
    }
    clearDismissTimer();
  }, [clearDismissTimer]);

  const handleResume = useCallback((): void => {
    if (!isPausedRef.current) {
      return;
    }
    isPausedRef.current = false;
    if (remainingDismissMsRef.current <= 0) {
      dismissToast();
      return;
    }
    scheduleDismiss(remainingDismissMsRef.current);
  }, [dismissToast, scheduleDismiss]);

  if (toast === null || toast.items.length === 0) {
    return null;
  }

  const isCoalesced = toast.items.length >= 2;
  const primaryItem = toast.items[0];
  /* v8 ignore next 3 */
  if (!primaryItem) {
    return null;
  }

  const eyebrowText = `UNLOCKED - ${toast.highestRarity.toUpperCase()}`;
  const titleText = isCoalesced
    ? `${String(toast.items.length)} Meatloaf Badges Unlocked! View in Trophy Yard`
    : primaryItem.title;
  const targetUrl = isCoalesced
    ? '/settings/profile?tab=achievements'
    : `/settings/profile?tab=achievements#${encodeURIComponent(primaryItem.slug)}`;

  const handleCardClick = (): void => {
    dismissToast();
    onNavigateTo(targetUrl);
  };

  return (
    <div
      className="kb-achievement-toast-host"
      data-testid="achievement-toast-host"
      aria-live="polite"
      aria-atomic="true"
    >
      <div
        className={`kb-achievement-toast kb-achievement-toast--${toast.highestRarity}`}
        role="status"
        data-testid="achievement-toast-card"
        data-rarity={toast.highestRarity}
        data-coalesced={isCoalesced ? 'true' : 'false'}
        onMouseEnter={handlePause}
        onMouseLeave={handleResume}
        onFocus={handlePause}
        onBlur={handleResume}
      >
        <button
          type="button"
          className="kb-achievement-toast__action"
          data-testid="achievement-toast-nav"
          onClick={handleCardClick}
        >
          <img
            className="kb-achievement-toast__thumb"
            src={toast.latestIconPath}
            alt=""
            width={44}
            height={44}
          />
          <span className="kb-achievement-toast__body">
            <span className="kb-achievement-toast__meta">
              <span
                className="kb-achievement-toast__eyebrow"
                data-testid="achievement-toast-eyebrow"
              >
                {eyebrowText}
              </span>
              {!isCoalesced && (
                <span
                  className="kb-achievement-toast__counter"
                  data-testid="achievement-toast-counter"
                >
                  {`${primaryItem.metric_value.toLocaleString()} / ${primaryItem.threshold_value.toLocaleString()}`}
                </span>
              )}
            </span>
            <span
              className="kb-achievement-toast__title"
              data-testid="achievement-toast-title"
            >
              {titleText}
            </span>
          </span>
        </button>

        <button
          type="button"
          className="kb-achievement-toast__close"
          data-testid="achievement-toast-dismiss"
          aria-label="Dismiss achievement notification"
          onClick={dismissToast}
        >
          ×
        </button>
      </div>
    </div>
  );
}

function AchievementToastHostWithRouter(): JSX.Element {
  const navigate = useNavigate();
  const handleNavigate = useCallback(
    (targetPath: string): void => {
      void navigate(targetPath);
    },
    [navigate],
  );
  return <AchievementToastHostInner onNavigateTo={handleNavigate} />;
}

/* v8 ignore start */
function AchievementToastHostWithoutRouter(): JSX.Element {
  const handleNavigate = useCallback((targetPath: string): void => {
    if (typeof window !== 'undefined') {
      window.location.assign(targetPath);
    }
  }, []);
  return <AchievementToastHostInner onNavigateTo={handleNavigate} />;
}
/* v8 ignore stop */

/**
 * Global achievement toast host mounted in AppShell.
 */
export function AchievementToastHost(): JSX.Element {
  const inRouter = useInRouterContext();
  if (inRouter) {
    return <AchievementToastHostWithRouter />;
  }
  return <AchievementToastHostWithoutRouter />;
}
