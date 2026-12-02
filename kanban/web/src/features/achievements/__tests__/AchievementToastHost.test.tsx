// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, act, cleanup } from '@testing-library/react';
import React from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, useLocation } from 'react-router';
import { RealtimeClient, setRealtimeClient } from '../../../api/realtime';
import { RealtimeProvider } from '../../../realtime';
import {
  AchievementToastHost,
  TOAST_AUTO_DISMISS_MS,
  TOAST_BURST_COALESCE_MS,
} from '../AchievementToastHost';
import {
  isAchievementUnlockedPayload,
  type AchievementRarity,
  type AchievementUnlockedPayload,
} from '../telemetryTypes';
import {
  clearSilentUnread,
  getSilentUnreadSnapshot,
  incrementSilentUnread,
} from '../silentUnreadStore';

function LocationTracker(): React.JSX.Element {
  const loc = useLocation();
  return (
    <div data-testid="location-tracker">
      {`${loc.pathname}${loc.search}${loc.hash}`}
    </div>
  );
}

function makePayload(
  overrides: Partial<AchievementUnlockedPayload> = {},
): AchievementUnlockedPayload {
  return {
    event: 'ACHIEVEMENT_UNLOCKED',
    achievement_id: 'ach-1',
    slug: 'sniff-test-tier-1',
    series_slug: 'sniff-test',
    tier: 1,
    title: 'Sniff Test',
    description: 'Read your first work item end to end.',
    rarity: 'gold',
    category: 'reading',
    icon_asset_path: '/assets/meatloaf/02-sniff-test-reader.webp',
    metric_key: 'view.full_read.any',
    metric_value: 1,
    threshold_value: 1,
    unlocked_at: '2026-12-01T20:00:00Z',
    silent: false,
    ...overrides,
  };
}

describe('AchievementToastHost and telemetryTypes', () => {
  let queryClient: QueryClient;
  let realtimeClient: RealtimeClient;

  beforeEach(() => {
    clearSilentUnread();
    vi.useFakeTimers();
    queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    realtimeClient = new RealtimeClient({
      session: { authenticated: true, mfa_pending: false, principal_id: 'usr-1' },
    });
    setRealtimeClient(realtimeClient);
  });

  afterEach(() => {
    cleanup();
    realtimeClient.resetForTesting();
    setRealtimeClient(null);
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  function renderHost(initialPath = '/projects/KAN/issues'): ReturnType<typeof render> {
    return render(
      <QueryClientProvider client={queryClient}>
        <RealtimeProvider
          client={realtimeClient}
          autoConnect={false}
          session={{ authenticated: true, mfa_pending: false, principal_id: 'usr-1' }}
        >
          <MemoryRouter initialEntries={[initialPath]}>
            <AchievementToastHost />
            <LocationTracker />
          </MemoryRouter>
        </RealtimeProvider>
      </QueryClientProvider>,
    );
  }

  function emitUnlock(
    id: string,
    payloadOverrides: Partial<AchievementUnlockedPayload> = {},
  ): void {
    realtimeClient.simulateEvent({
      id,
      channel: 'notifications:self',
      type: 'notification.achievement_unlocked',
      payload: makePayload(payloadOverrides) as unknown as Record<string, unknown>,
    });
  }

  it('validates AchievementUnlockedPayload via isAchievementUnlockedPayload guard', () => {
    expect(isAchievementUnlockedPayload(null)).toBe(false);
    expect(isAchievementUnlockedPayload([])).toBe(false);
    expect(isAchievementUnlockedPayload({ event: 'OTHER' })).toBe(false);
    expect(isAchievementUnlockedPayload(makePayload({ rarity: 'mythic' as AchievementRarity }))).toBe(false);
    expect(isAchievementUnlockedPayload(makePayload())).toBe(true);
  });

  it('renders single unlock toast, invalidates myAchievements, and has zero inline styles', () => {
    const invalidateSpy = vi.spyOn(queryClient, 'invalidateQueries');
    const { container } = renderHost();

    // Unrelated event topic is ignored
    act(() => {
      realtimeClient.simulateEvent({
        id: 'evt-other',
        channel: 'notifications:self',
        type: 'notification.created',
        payload: { id: 'n1' },
      });
    });
    expect(screen.queryByTestId('achievement-toast-card')).toBeNull();

    // Invalid payload is ignored
    act(() => {
      realtimeClient.simulateEvent({
        id: 'evt-bad',
        channel: 'notifications:self',
        type: 'notification.achievement_unlocked',
        payload: { event: 'WRONG' },
      });
    });
    expect(screen.queryByTestId('achievement-toast-card')).toBeNull();

    act(() => {
      emitUnlock('evt-1', {
        rarity: 'gold',
        title: 'Context Hound',
        slug: 'context-hound',
        metric_value: 100,
        threshold_value: 100,
      });
    });

    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ['myAchievements'] });
    const card = screen.getByTestId('achievement-toast-card');
    expect(card.className).toContain('kb-achievement-toast--gold');
    expect(screen.getByTestId('achievement-toast-eyebrow').textContent).toBe('UNLOCKED - GOLD');
    expect(screen.getByTestId('achievement-toast-counter').textContent).toBe('100 / 100');
    expect(screen.getByTestId('achievement-toast-title').textContent).toBe('Context Hound');

    const img = card.querySelector('img');
    expect(img?.getAttribute('src')).toBe('/assets/meatloaf/02-sniff-test-reader.webp');
    expect(container.querySelectorAll('[style]')).toHaveLength(0);
  });

  it('suppresses popup when silent=true while still invalidating myAchievements', () => {
    const invalidateSpy = vi.spyOn(queryClient, 'invalidateQueries');
    renderHost();

    act(() => {
      emitUnlock('evt-silent', { silent: true, title: 'Silent Badge' });
    });

    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ['myAchievements'] });
    expect(screen.queryByTestId('achievement-toast-card')).toBeNull();
    expect(getSilentUnreadSnapshot()).toBe(1);
    act(() => {
      incrementSilentUnread(0);
      expect(getSilentUnreadSnapshot()).toBe(1);
      clearSilentUnread();
      clearSilentUnread();
    });
    expect(getSilentUnreadSnapshot()).toBe(0);
  });

  it('sanitizes untrusted icon_asset_path values and supports all 5 rarity classes', () => {
    renderHost();
    const rarities: AchievementRarity[] = ['common', 'silver', 'gold', 'epic', 'legendary'];

    for (const [idx, rarity] of rarities.entries()) {
      act(() => {
        emitUnlock(`evt-rarity-${String(idx)}`, {
          achievement_id: `ach-r-${String(idx)}`,
          rarity,
          icon_asset_path: 'https://evil.example/payload.webp',
        });
      });

      const card = screen.getByTestId('achievement-toast-card');
      expect(card.className).toContain(`kb-achievement-toast--${rarity}`);
      expect(card.querySelector('img')?.getAttribute('src')).toBe(
        '/assets/meatloaf/01-first-kanban-thrill.webp',
      );

      // Advance past burst window so next rarity renders individually
      act(() => {
        vi.advanceTimersByTime(TOAST_BURST_COALESCE_MS + 100);
      });
    }
  });

  it('pauses 5.5s auto-dismiss on hover/focus and resumes for remaining duration', () => {
    renderHost();

    act(() => {
      emitUnlock('evt-hover');
    });
    expect(screen.getByTestId('achievement-toast-card')).toBeDefined();

    // Hover at 3000ms (2500ms remaining)
    act(() => {
      vi.advanceTimersByTime(3000);
    });
    fireEvent.mouseEnter(screen.getByTestId('achievement-toast-card'));

    // Advance 10s while hovered -> still visible
    act(() => {
      vi.advanceTimersByTime(10000);
    });
    expect(screen.getByTestId('achievement-toast-card')).toBeDefined();

    // Leave hover -> dismisses after remaining 2500ms
    fireEvent.mouseLeave(screen.getByTestId('achievement-toast-card'));
    act(() => {
      vi.advanceTimersByTime(2499);
    });
    expect(screen.getByTestId('achievement-toast-card')).toBeDefined();

    act(() => {
      vi.advanceTimersByTime(1);
    });
    expect(screen.queryByTestId('achievement-toast-card')).toBeNull();
  });

  it('coalesces >= 2 unlocks within 2.5s and navigates cleanly on click or dismisses on x', () => {
    renderHost();

    act(() => {
      emitUnlock('evt-b1', {
        achievement_id: 'ach-b1',
        slug: 'first-thrill',
        rarity: 'common',
        title: 'First Kanban Thrill',
      });
    });

    act(() => {
      vi.advanceTimersByTime(1000);
      emitUnlock('evt-b2', {
        achievement_id: 'ach-b2',
        slug: 'all-knowing-blue-eyes',
        rarity: 'legendary',
        title: 'All-Knowing Blue Eyes',
      });
    });

    const card = screen.getByTestId('achievement-toast-card');
    expect(card.getAttribute('data-coalesced')).toBe('true');
    expect(card.className).toContain('kb-achievement-toast--legendary');
    expect(screen.getByTestId('achievement-toast-title').textContent).toBe(
      '2 Meatloaf Badges Unlocked! View in Trophy Yard',
    );

    // Click coalesced card -> navigates to Trophy Yard
    fireEvent.click(screen.getByTestId('achievement-toast-nav'));
    expect(screen.queryByTestId('achievement-toast-card')).toBeNull();
    expect(screen.getByTestId('location-tracker').textContent).toBe(
      '/settings/profile?tab=achievements',
    );

    // Single unlock click -> navigates to /settings/profile?tab=achievements#<slug>
    act(() => {
      emitUnlock('evt-single-nav', {
        achievement_id: 'ach-single',
        slug: 'nose-boop',
        rarity: 'epic',
        title: 'Meatloaf Boop!',
      });
    });
    fireEvent.click(screen.getByTestId('achievement-toast-nav'));
    expect(screen.getByTestId('location-tracker').textContent).toBe(
      '/settings/profile?tab=achievements#nose-boop',
    );

    // Dismiss button removes toast without changing route
    act(() => {
      emitUnlock('evt-dismiss', {
        achievement_id: 'ach-dismiss',
        slug: 'dismiss-me',
      });
    });
    fireEvent.click(screen.getByTestId('achievement-toast-dismiss'));
    expect(screen.queryByTestId('achievement-toast-card')).toBeNull();
    expect(screen.getByTestId('location-tracker').textContent).toBe(
      '/settings/profile?tab=achievements#nose-boop',
    );

    // Auto-dismiss without hover after 5500ms
    act(() => {
      emitUnlock('evt-auto', {
        achievement_id: 'ach-auto',
        slug: 'auto-dismiss',
      });
      vi.advanceTimersByTime(TOAST_AUTO_DISMISS_MS);
    });
    expect(screen.queryByTestId('achievement-toast-card')).toBeNull();
  });

  it('handles topic fallback, duplicate burst ids, idempotent pause/resume, and routerless rendering', () => {
    renderHost();

    // Event with empty type and topic field fallback + duplicate burst achievement_id
    act(() => {
      realtimeClient.simulateEvent({
        id: 'evt-topic-1',
        channel: 'notifications:self',
        type: '',
        payload: makePayload({
          achievement_id: 'ach-dup',
          title: 'First Title',
        }) as unknown as Record<string, unknown>,
      });
      // Simulate raw topic property on event object
      realtimeClient.simulateEvent({
        id: 'evt-topic-2',
        channel: 'notifications:self',
        type: '',
        topic: 'notification.achievement_unlocked',
        payload: makePayload({
          achievement_id: 'ach-dup',
          title: 'Duplicate ID Title',
        }) as unknown as Record<string, unknown>,
      } as unknown as Parameters<typeof realtimeClient.simulateEvent>[0]);
    });

    const card = screen.getByTestId('achievement-toast-card');
    expect(card.getAttribute('data-coalesced')).toBe('false');

    // Duplicate pause (mouseEnter then focus) and resume (mouseLeave then blur)
    fireEvent.mouseEnter(card);
    fireEvent.focus(card);
    // Emit another unlock while hovered (exercises isPausedRef check inside scheduleDismiss)
    act(() => {
      emitUnlock('evt-while-hovered', {
        achievement_id: 'ach-while-hovered',
        title: 'While Hovered',
      });
    });
    fireEvent.mouseLeave(card);
    fireEvent.blur(card);

    // Pause after wall clock exceeded remainingMs, then resume -> dismisses immediately
    act(() => {
      vi.setSystemTime(Date.now() + 6000);
    });
    fireEvent.mouseEnter(card);
    fireEvent.mouseLeave(card);
    expect(screen.queryByTestId('achievement-toast-card')).toBeNull();

    // Render without Router or QueryClientProvider (uses fallback getRealtimeClient)
    cleanup();
    render(<AchievementToastHost />);
    act(() => {
      emitUnlock('evt-no-router', {
        achievement_id: 'ach-no-router',
        title: 'Routerless Toast',
      });
    });
    expect(screen.getByTestId('achievement-toast-title').textContent).toBe('Routerless Toast');
  });
});
