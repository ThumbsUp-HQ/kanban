// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import React, { useEffect, useMemo, useRef, useState, type JSX } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  fetchMyAchievements,
  sendMascotBoop,
  updateAchievementPreferences,
  type AchievementRarity,
  type AchievementToastMode,
  type SeriesProgressItem,
  type SingleMilestoneItem,
  type UserAchievementsResponse,
} from './achievementsApi';
import { TrophyCard } from './TrophyCard';
import './TrophyYard.css';

export interface TrophyYardPanelProps {
  highlightedSlug?: string | undefined;
}

type StatusFilter = 'all' | 'in_progress' | 'completed';

const MAX_PINNED_SLOTS = 3;
const BOOP_SHORT_TARGET = 5;
const BOOP_SHORT_WINDOW_MS = 10_000;
const BOOP_LONG_TARGET = 20;
const BOOP_LONG_WINDOW_MS = 60_000;

const TOAST_MODE_OPTIONS: readonly {
  value: AchievementToastMode;
  label: string;
}[] = [
  { value: 'all', label: 'All Celebrations' },
  { value: 'rare_plus', label: 'Rare & Above' },
  { value: 'silent', label: 'Silent' },
];

const STATUS_FILTER_OPTIONS: readonly {
  value: StatusFilter;
  label: string;
}[] = [
  { value: 'all', label: 'All' },
  { value: 'in_progress', label: 'In Progress' },
  { value: 'completed', label: 'Completed' },
];

interface ResolvedPinnedBadge {
  achievementId: string;
  title: string;
  description: string;
  rarity: AchievementRarity;
  iconAssetPath: string;
}

function formatCategoryLabel(raw: string): string {
  return raw
    .split(/[_-]+/)
    .filter(Boolean)
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
    .join(' ');
}

function resolvePinnedBadge(
  data: UserAchievementsResponse,
  achievementId: string,
): ResolvedPinnedBadge | null {
  for (const series of data.series_progress) {
    const tier = series.tiers.find((t) => t.achievement_id === achievementId);
    if (tier) {
      return {
        achievementId,
        title: tier.title,
        description: tier.description,
        rarity: tier.rarity,
        iconAssetPath: series.icon_asset_path,
      };
    }
  }
  const single = data.single_milestones.find((m) => m.achievement_id === achievementId);
  if (single) {
    return {
      achievementId,
      title: single.title,
      description: single.description,
      rarity: single.rarity,
      iconAssetPath: single.icon_asset_path,
    };
  }
  return null;
}

function isSeriesUnlocked(series: SeriesProgressItem): boolean {
  return series.highest_unlocked_tier > 0 || series.tiers.some((tier) => tier.unlocked);
}

function isMilestoneUnlocked(milestone: SingleMilestoneItem): boolean {
  return milestone.unlocked;
}

function matchesSeriesStatus(series: SeriesProgressItem, status: StatusFilter): boolean {
  if (status === 'all') return true;
  if (status === 'in_progress') return series.next_threshold !== null;
  return series.next_threshold === null;
}

function matchesSingleStatus(_milestone: SingleMilestoneItem, status: StatusFilter): boolean {
  return status !== 'in_progress';
}

export function TrophyYardPanel({ highlightedSlug }: TrophyYardPanelProps): JSX.Element {
  const queryClient = useQueryClient();
  const [statusFilter, setStatusFilter] = useState<StatusFilter>('all');
  const [categoryFilter, setCategoryFilter] = useState<string>('all');
  const [boopCount, setBoopCount] = useState<number>(0);
  const boopTimestampsRef = useRef<number[]>([]);
  const [boopFeedback, setBoopFeedback] = useState<string | null>(null);
  const [prefError, setPrefError] = useState<string | null>(null);
  const [nowMs, setNowMs] = useState<number>(() => Date.now());

  const {
    data,
    isLoading,
    isError,
    error,
    refetch,
  } = useQuery<UserAchievementsResponse>({
    queryKey: ['myAchievements'],
    queryFn: fetchMyAchievements,
  });

  const prefsMutation = useMutation({
    mutationFn: updateAchievementPreferences,
    onSuccess: () => {
      setPrefError(null);
      void queryClient.invalidateQueries({ queryKey: ['myAchievements'] });
      void queryClient.invalidateQueries({ queryKey: ['userPreferences'] });
    },
    onError: (err: unknown) => {
      setPrefError(err instanceof Error ? err.message : 'Failed to update Trophy Yard preferences.');
    },
  });

  useEffect(() => {
    if (!highlightedSlug || !data || typeof document === 'undefined') {
      return;
    }
    const target = document.getElementById(highlightedSlug);
    if (target && typeof target.scrollIntoView === 'function') {
      target.scrollIntoView({ behavior: 'smooth', block: 'center' });
    }
  }, [highlightedSlug, data]);

  const focusMuteUntilMs = data?.summary.focus_mute_until
    ? new Date(data.summary.focus_mute_until).getTime()
    : 0;

  useEffect(() => {
    if (focusMuteUntilMs <= 0) {
      return;
    }
    const remainingMs = Math.max(0, focusMuteUntilMs - Date.now());
    const timer = setTimeout(() => {
      setNowMs(Date.now());
    }, remainingMs + 100);
    return () => {
      clearTimeout(timer);
    };
  }, [focusMuteUntilMs]);

  const unlockedSeries = useMemo(() => {
    if (!data) return [];
    return data.series_progress.filter(isSeriesUnlocked);
  }, [data]);

  const unlockedMilestones = useMemo(() => {
    if (!data) return [];
    return data.single_milestones.filter(isMilestoneUnlocked);
  }, [data]);

  const hasUnlockedBadges = unlockedSeries.length > 0 || unlockedMilestones.length > 0;

  const categories = useMemo(() => {
    const seen = new Set<string>();
    for (const series of unlockedSeries) {
      if (series.category) seen.add(series.category);
    }
    for (const milestone of unlockedMilestones) {
      if (milestone.category) seen.add(milestone.category);
    }
    return Array.from(seen).sort((a, b) => a.localeCompare(b));
  }, [unlockedSeries, unlockedMilestones]);

  const filteredSeries = useMemo(() => {
    return unlockedSeries.filter((series) => {
      if (!matchesSeriesStatus(series, statusFilter)) return false;
      if (categoryFilter !== 'all' && series.category !== categoryFilter) return false;
      return true;
    });
  }, [unlockedSeries, statusFilter, categoryFilter]);

  const filteredMilestones = useMemo(() => {
    return unlockedMilestones.filter((milestone) => {
      if (!matchesSingleStatus(milestone, statusFilter)) return false;
      if (categoryFilter !== 'all' && milestone.category !== categoryFilter) return false;
      return true;
    });
  }, [unlockedMilestones, statusFilter, categoryFilter]);

  const handleBoop = async (): Promise<void> => {
    const now = Date.now();
    const within60s = [
      ...boopTimestampsRef.current.filter((ts) => now - ts <= BOOP_LONG_WINDOW_MS),
      now,
    ];
    boopTimestampsRef.current = within60s;
    const within10s = within60s.filter((ts) => now - ts <= BOOP_SHORT_WINDOW_MS);
    const shortCount = within10s.length;
    const longCount = within60s.length;
    const isTriggered = shortCount >= BOOP_SHORT_TARGET || longCount >= BOOP_LONG_TARGET;

    setBoopCount(shortCount);
    if (isTriggered) {
      setBoopFeedback('Meatloaf loved that! Refreshing badges...');
    } else {
      setBoopFeedback(
        `Boop ${String(shortCount)}/${String(BOOP_SHORT_TARGET)} in 10s (${String(longCount)}/${String(BOOP_LONG_TARGET)} in 60s)!`,
      );
    }

    try {
      await sendMascotBoop();
      if (isTriggered) {
        await queryClient.refetchQueries({ queryKey: ['myAchievements'] });
        setBoopFeedback('Meatloaf loved that! Check your badges below.');
      }
    } catch {
      // Telemetry failures never interrupt UI interaction
    }
  };

  const handleToastModeChange = (mode: AchievementToastMode): void => {
    prefsMutation.mutate({ achievement_toast_mode: mode });
  };

  const handleTogglePin = (achievementId: string, current: string[]): void => {
    const nextPins = current.includes(achievementId)
      ? current.filter((id) => id !== achievementId)
      : [...current, achievementId].slice(0, MAX_PINNED_SLOTS);
    prefsMutation.mutate({ pinned_achievement_ids: nextPins });
  };

  if (isLoading) {
    return (
      <section className="kb-trophy-yard" data-testid="trophy-yard-loading">
        <p className="kb-personal-settings-empty">Loading Trophy Yard...</p>
      </section>
    );
  }

  if (isError || !data) {
    return (
      <section className="kb-trophy-yard" data-testid="trophy-yard-error">
        <div className="kb-personal-settings-alert kb-personal-settings-alert-error" role="alert">
          <span>
            {error instanceof Error ? error.message : 'Unable to load Trophy Yard achievements.'}
          </span>
          <button
            type="button"
            className="kb-personal-settings-btn kb-personal-settings-btn-secondary"
            onClick={() => {
              void refetch();
            }}
          >
            Retry
          </button>
        </div>
      </section>
    );
  }

  const { summary } = data;
  const isFocusMuted = focusMuteUntilMs > nowMs;
  const maxPinsReached = summary.pinned_achievement_ids.length >= MAX_PINNED_SLOTS;
  const slots = [0, 1, 2] as const;

  return (
    <section className="kb-trophy-yard" data-testid="trophy-yard-panel">
      {prefError && (
        <div
          className="kb-personal-settings-alert kb-personal-settings-alert-error"
          role="alert"
          data-testid="trophy-yard-pref-error"
        >
          <span>{prefError}</span>
          <button
            type="button"
            className="kb-personal-settings-btn kb-personal-settings-btn-secondary"
            onClick={() => {
              setPrefError(null);
            }}
          >
            Dismiss
          </button>
        </div>
      )}

      {/* Achievement Summary Hero */}
      <div className="kb-trainer-card" data-testid="meatloaf-trainer-card">
        <div className="kb-trainer-hero-top">
          <div className="kb-trainer-identity">
            <button
              type="button"
              data-testid="meatloaf-boop-btn"
              className="kb-meatloaf-boop-btn"
              aria-label="Boop Meatloaf portrait"
              onClick={() => {
                void handleBoop();
              }}
            >
              <img
                src="/assets/meatloaf/28-meatloaf-nose-boop.webp"
                alt="Meatloaf the American Bulldog"
                className="kb-meatloaf-boop-img"
                draggable={false}
              />
              <span className="kb-meatloaf-boop-badge">
                {boopCount > 0 ? `${String(boopCount)}/${String(BOOP_SHORT_TARGET)}` : 'Boop!'}
              </span>
            </button>

            <div className="kb-trainer-meta">
              <span className="kb-trainer-eyebrow">Achievement Summary</span>
              <h2 className="kb-trainer-heading">
                {String(summary.total_unlocked)} / {String(summary.total_available)} Badges Unlocked
              </h2>
              <p className="kb-trainer-subcopy">
                {boopFeedback ??
                  'Unlock progressive achievement badges and rare milestones across human and agent workflows.'}
              </p>
            </div>
          </div>
        </div>

        <div className="kb-trainer-stats-grid">
          <div className="kb-trainer-stat-pill">
            <span className="kb-trainer-stat-value" data-testid="trainer-treat-score">
              {summary.treat_score.toLocaleString()}
            </span>
            <span className="kb-trainer-stat-label">Achievement Score</span>
          </div>
          <div className="kb-trainer-stat-pill">
            <span className="kb-trainer-stat-value" data-testid="trainer-human-actions">
              {summary.human_actions_total.toLocaleString()}
            </span>
            <span className="kb-trainer-stat-label">Human Actions</span>
          </div>
          <div className="kb-trainer-stat-pill">
            <span className="kb-trainer-stat-value" data-testid="trainer-agent-actions">
              {summary.agent_delegated_total.toLocaleString()}
            </span>
            <span className="kb-trainer-stat-label">Agent-Delegated</span>
          </div>
          <div className="kb-trainer-stat-pill">
            <span className="kb-trainer-stat-value" data-testid="trainer-current-streak">
              {(summary.current_zero_defect_streak ?? 0).toLocaleString()}
            </span>
            <span className="kb-trainer-stat-label">Zero-Defect Streak</span>
            <span className="kb-trainer-stat-sublabel">
              Best:{' '}
              <span data-testid="trainer-best-streak">
                {summary.best_zero_defect_streak.toLocaleString()}
              </span>
            </span>
          </div>
        </div>

        <div className="kb-trainer-controls-grid">
          <div className="kb-toast-mode-block">
            <span className="kb-block-label">Celebration Toast Mode</span>
            <div className="kb-toast-mode-group" role="group" aria-label="Celebration Toast Mode">
              {TOAST_MODE_OPTIONS.map((opt) => {
                const isActive = summary.achievement_toast_mode === opt.value;
                return (
                  <button
                    key={opt.value}
                    type="button"
                    data-testid={`toast-mode-${opt.value}`}
                    aria-pressed={isActive}
                    disabled={prefsMutation.isPending}
                    className={`kb-toast-mode-btn ${isActive ? 'kb-toast-mode-btn--active' : ''}`}
                    onClick={() => {
                      handleToastModeChange(opt.value);
                    }}
                  >
                    {opt.label}
                  </button>
                );
              })}
              <button
                type="button"
                data-testid="focus-mute-btn"
                aria-pressed={isFocusMuted}
                disabled={prefsMutation.isPending}
                className={`kb-toast-mode-btn ${isFocusMuted ? 'kb-toast-mode-btn--active' : ''}`}
                onClick={() => {
                  prefsMutation.mutate({ focus_mute_minutes: isFocusMuted ? 0 : 60 });
                }}
              >
                {isFocusMuted ? 'Focus Muted (1h)' : '1h Focus Mute'}
              </button>
            </div>
          </div>

          <div className="kb-pinned-showcase-block">
            <span className="kb-block-label">
              Pinned Showcase ({String(summary.pinned_achievement_ids.length)} /{' '}
              {String(MAX_PINNED_SLOTS)})
            </span>
            <div className="kb-pinned-slots" data-testid="pinned-showcase">
              {slots.map((slotIndex) => {
                const pinnedId = summary.pinned_achievement_ids[slotIndex];
                const resolved = pinnedId ? resolvePinnedBadge(data, pinnedId) : null;
                if (!resolved) {
                  return (
                    <div
                      key={slotIndex}
                      data-testid={`pinned-slot-${String(slotIndex)}`}
                      className="kb-pinned-slot"
                    >
                      <span className="kb-pinned-slot-empty">Empty Showcase Slot</span>
                    </div>
                  );
                }

                return (
                  <div
                    key={resolved.achievementId}
                    data-testid={`pinned-slot-${String(slotIndex)}`}
                    className={`kb-pinned-slot kb-pinned-slot--filled kb-pinned-slot--${resolved.rarity}`}
                    title={`${resolved.title} - ${resolved.description}`}
                  >
                    <img
                      src={resolved.iconAssetPath}
                      alt={resolved.title}
                      className="kb-pinned-slot-thumb"
                    />
                    <div className="kb-pinned-slot-info">
                      <span className="kb-pinned-slot-title">{resolved.title}</span>
                      <span className="kb-pinned-slot-rarity">{resolved.rarity}</span>
                    </div>
                    <button
                      type="button"
                      data-testid={`unpin-slot-${String(slotIndex)}`}
                      className="kb-pinned-unpin-btn"
                      aria-label={`Unpin ${resolved.title}`}
                      disabled={prefsMutation.isPending}
                      onClick={() => {
                        handleTogglePin(resolved.achievementId, summary.pinned_achievement_ids);
                      }}
                    >
                      {'\u00d7'}
                    </button>
                  </div>
                );
              })}
            </div>
          </div>
        </div>
      </div>

      {hasUnlockedBadges ? (
        <>
          {/* Filter Chips */}
          <div className="kb-trophy-filters" data-testid="trophy-filters">
            <div className="kb-filter-row" role="group" aria-label="Status filters">
              {STATUS_FILTER_OPTIONS.map((opt) => (
                <button
                  key={opt.value}
                  type="button"
                  data-testid={`filter-status-${opt.value}`}
                  aria-pressed={statusFilter === opt.value}
                  className={`kb-filter-chip ${statusFilter === opt.value ? 'kb-filter-chip--active' : ''}`}
                  onClick={() => {
                    setStatusFilter(opt.value);
                  }}
                >
                  {opt.label}
                </button>
              ))}
            </div>

            {categories.length > 0 && (
              <div className="kb-filter-row" role="group" aria-label="Category filters">
                <button
                  type="button"
                  data-testid="filter-category-all"
                  aria-pressed={categoryFilter === 'all'}
                  className={`kb-filter-chip ${categoryFilter === 'all' ? 'kb-filter-chip--active' : ''}`}
                  onClick={() => {
                    setCategoryFilter('all');
                  }}
                >
                  All Categories
                </button>
                {categories.map((cat) => (
                  <button
                    key={cat}
                    type="button"
                    data-testid={`filter-category-${cat}`}
                    aria-pressed={categoryFilter === cat}
                    className={`kb-filter-chip ${categoryFilter === cat ? 'kb-filter-chip--active' : ''}`}
                    onClick={() => {
                      setCategoryFilter(cat);
                    }}
                  >
                    {formatCategoryLabel(cat)}
                  </button>
                ))}
              </div>
            )}
          </div>

          {filteredSeries.length === 0 && filteredMilestones.length === 0 ? (
            <div className="kb-trophy-empty-state" data-testid="trophy-empty-filter">
              <img
                src="/assets/meatloaf/01-first-kanban-thrill.webp"
                alt="Meatloaf waiting for matching badges"
                className="kb-trophy-empty-avatar"
                draggable={false}
              />
              <h3 className="kb-trophy-empty-title">No unlocked badges match these filters</h3>
              <p className="kb-trophy-empty-copy">
                Try another category or reset your filters to view your unlocked badges.
              </p>
              <button
                type="button"
                className="kb-personal-settings-btn kb-personal-settings-btn-secondary"
                onClick={() => {
                  setStatusFilter('all');
                  setCategoryFilter('all');
                }}
              >
                Reset Filters
              </button>
            </div>
          ) : (
            <>
              {filteredSeries.length > 0 && (
                <div className="kb-trophy-section" data-testid="series-progress-section">
                  <div className="kb-trophy-section-header">
                    <h3 className="kb-trophy-section-title">Progressive Series</h3>
                    <span className="kb-trophy-section-count">
                      {String(filteredSeries.length)} series
                    </span>
                  </div>
                  <div className="kb-trophy-grid">
                    {filteredSeries.map((series) => (
                      <TrophyCard
                        key={series.series_slug}
                        kind="series"
                        series={series}
                        pinnedIds={summary.pinned_achievement_ids}
                        maxPinsReached={maxPinsReached}
                        isPinUpdating={prefsMutation.isPending}
                        onTogglePin={(achievementId) => {
                          handleTogglePin(achievementId, summary.pinned_achievement_ids);
                        }}
                        highlightedSlug={highlightedSlug}
                      />
                    ))}
                  </div>
                </div>
              )}

              {filteredMilestones.length > 0 && (
                <div className="kb-trophy-section" data-testid="single-milestones-section">
                  <div className="kb-trophy-section-header">
                    <h3 className="kb-trophy-section-title">Single-Shot & Secret Milestones</h3>
                    <span className="kb-trophy-section-count">
                      {String(filteredMilestones.length)} milestones
                    </span>
                  </div>
                  <div className="kb-trophy-grid">
                    {filteredMilestones.map((milestone) => (
                      <TrophyCard
                        key={milestone.achievement_id}
                        kind="single"
                        milestone={milestone}
                        pinnedIds={summary.pinned_achievement_ids}
                        maxPinsReached={maxPinsReached}
                        isPinUpdating={prefsMutation.isPending}
                        onTogglePin={(achievementId) => {
                          handleTogglePin(achievementId, summary.pinned_achievement_ids);
                        }}
                        highlightedSlug={highlightedSlug}
                      />
                    ))}
                  </div>
                </div>
              )}
            </>
          )}
        </>
      ) : (
        <div className="kb-trophy-empty-state" data-testid="trophy-empty-unlocked">
          <img
            src="/assets/meatloaf/01-first-kanban-thrill.webp"
            alt="Meatloaf waiting to celebrate your first badge"
            className="kb-trophy-empty-avatar"
            draggable={false}
          />
          <h3 className="kb-trophy-empty-title">No badges unlocked yet</h3>
          <p className="kb-trophy-empty-copy">
            Earned badges appear here automatically as you use 👍kanban: move cards, ship
            issues, pass quality gates, or boop Meatloaf above to unlock your first badge.
          </p>
        </div>
      )}
    </section>
  );
}
