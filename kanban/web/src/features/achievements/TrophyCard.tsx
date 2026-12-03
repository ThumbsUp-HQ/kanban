// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import React, { useId, useState, type JSX } from 'react';
import { MeatloafCardFrame } from './MeatloafCardFrame';
import type {
  AchievementRarity,
  SeriesActorChannel,
  SeriesProgressItem,
  SingleMilestoneItem,
} from './achievementsApi';

interface CommonTrophyCardProps {
  pinnedIds: string[];
  maxPinsReached: boolean;
  isPinUpdating: boolean;
  onTogglePin: (achievementId: string) => void;
  highlightedSlug?: string | undefined;
}

export type TrophyCardProps =
  | (CommonTrophyCardProps & {
      kind: 'series';
      series: SeriesProgressItem;
    })
  | (CommonTrophyCardProps & {
      kind: 'single';
      milestone: SingleMilestoneItem;
    });

const RARITY_LABELS: Readonly<Record<AchievementRarity, string>> = {
  common: 'Common',
  silver: 'Silver',
  gold: 'Gold',
  epic: 'Epic',
  legendary: 'Legendary',
};

const CHANNEL_LABELS: Readonly<Record<SeriesActorChannel, string>> = {
  human: 'Human',
  agent_delegated: 'Agent Token',
  all: 'Human + Agent',
};

function formatUnlockDate(raw: string | null): string {
  if (!raw) return 'Locked';
  const parsed = new Date(raw);
  if (Number.isNaN(parsed.getTime())) {
    return `Unlocked ${raw}`;
  }
  return `Unlocked ${parsed.toLocaleDateString()}`;
}

interface CardArtworkProps {
  src: string;
  alt: string;
  rarity: AchievementRarity;
  caption: string;
  locked: boolean;
  secretLocked: boolean;
}

function CardArtwork({
  src,
  alt,
  rarity,
  caption,
  locked,
  secretLocked,
}: CardArtworkProps): JSX.Element {
  const frameClasses = [
    'kb-trophy-meatloaf-frame',
    locked && !secretLocked ? 'kb-trophy-meatloaf-frame--locked' : '',
  ]
    .filter(Boolean)
    .join(' ');

  return (
    <MeatloafCardFrame
      rarity={rarity}
      caption={caption}
      src={src}
      alt={secretLocked ? 'Locked secret Meatloaf badge silhouette' : alt}
      secretLocked={secretLocked}
      size="sm"
      className={frameClasses}
    />
  );
}

function SeriesTrophyCard({
  series,
  pinnedIds,
  maxPinsReached,
  isPinUpdating,
  onTogglePin,
  highlightedSlug,
}: CommonTrophyCardProps & { series: SeriesProgressItem }): JSX.Element {
  const defaultIndex = (() => {
    if (highlightedSlug) {
      const matchIdx = series.tiers.findIndex((t) => t.slug === highlightedSlug);
      if (matchIdx >= 0) return matchIdx;
    }
    let lastUnlocked = -1;
    series.tiers.forEach((t, idx) => {
      if (t.unlocked) lastUnlocked = idx;
    });
    return lastUnlocked >= 0 ? lastUnlocked : 0;
  })();

  const tooltipId = useId();
  const [selectedIndex, setSelectedIndex] = useState<number>(defaultIndex);
  const clampedIndex = Math.min(Math.max(selectedIndex, 0), Math.max(series.tiers.length - 1, 0));
  const activeTier = series.tiers[clampedIndex] ?? series.tiers[0];

  if (!activeTier) {
    return <div className="kb-trophy-card" data-testid={`series-card-${series.series_slug}`} />;
  }

  const highestUnlockedTierObj = [...series.tiers].reverse().find((t) => t.unlocked) ?? null;
  const pinnableId = activeTier.unlocked
    ? activeTier.achievement_id
    : (highestUnlockedTierObj?.achievement_id ?? null);
  const isPinned = pinnableId !== null && pinnedIds.includes(pinnableId);
  const hasAnyUnlock = series.highest_unlocked_tier > 0;

  const isHighlighted =
    highlightedSlug !== undefined &&
    (highlightedSlug === series.series_slug ||
      series.tiers.some((tier) => tier.slug === highlightedSlug));

  const targetThreshold = series.next_threshold ?? activeTier.threshold_value;
  const nextLockedTier = series.tiers.find((tier) => !tier.unlocked) ?? null;
  const remainingToNext =
    series.next_threshold !== null ? Math.max(0, series.next_threshold - series.current_value) : 0;
  const pctRounded = Math.round(series.progress_pct);
  const previousEarnedTiers = series.tiers.filter(
    (t) => t.tier < activeTier.tier && t.unlocked,
  );
  const currentEarnedText = activeTier.unlocked
    ? `Tier ${String(activeTier.tier)} (${activeTier.title}) earned: ${activeTier.description}`
    : `Tier ${String(activeTier.tier)} (${activeTier.title}) goal: ${activeTier.description}`;
  const previousEarnedText =
    previousEarnedTiers.length > 0
      ? `Previously earned: ${previousEarnedTiers
          .map((t) => `T${String(t.tier)} ${t.title} (${t.description})`)
          .join('; ')}`
      : activeTier.tier > 1
        ? 'Previously earned: Complete earlier tiers first'
        : 'Previously earned: Starting tier';

  return (
    <article
      id={series.series_slug}
      data-testid={`series-card-${series.series_slug}`}
      className={[
        'kb-trophy-card',
        `kb-trophy-card--rarity-${activeTier.rarity}`,
        hasAnyUnlock ? 'kb-trophy-card--unlocked' : 'kb-trophy-card--locked',
        isHighlighted ? 'kb-trophy-card--highlighted' : '',
      ]
        .filter(Boolean)
        .join(' ')}
    >
      {series.tiers.map((tier) => (
        <span key={tier.achievement_id} id={tier.slug} className="sr-only" aria-hidden="true" />
      ))}

      <div className="kb-trophy-hover-zone" tabIndex={0} aria-describedby={tooltipId}>
        <div className="kb-trophy-card-top">
          <CardArtwork
            src={series.icon_asset_path}
            alt={activeTier.title}
            rarity={activeTier.rarity}
            caption={`Tier ${String(activeTier.tier)}`}
            locked={!activeTier.unlocked}
            secretLocked={false}
          />
          <div className="kb-trophy-header-info">
            <div className="kb-trophy-badges-row">
              <span className={`kb-rarity-pill kb-rarity-pill--${activeTier.rarity}`}>
                {RARITY_LABELS[activeTier.rarity]}
              </span>
              <span className="kb-channel-pill">{CHANNEL_LABELS[series.actor_channel]}</span>
            </div>
            <h3 className="kb-trophy-title">{activeTier.title}</h3>
            <p className="kb-trophy-desc">{activeTier.description}</p>
          </div>
        </div>

        <div
          id={tooltipId}
          className="kb-trophy-hover-tooltip"
          role="tooltip"
          data-testid="trophy-hover-tooltip"
        >
          <span className="kb-trophy-tooltip-heading">{currentEarnedText}</span>
          <span className="kb-trophy-tooltip-prev">{previousEarnedText}</span>
        </div>
      </div>

      <div
        className="kb-tier-pips"
        role="group"
        aria-label={`${series.series_slug} tiers`}
        data-testid={`tier-pips-${series.series_slug}`}
      >
        {series.tiers.map((tier, idx) => {
          const isSelected = idx === clampedIndex;
          return (
            <button
              key={tier.achievement_id}
              type="button"
              data-testid={`tier-pip-${series.series_slug}-${String(tier.tier)}`}
              aria-pressed={isSelected}
              title={`Tier ${String(tier.tier)}: ${tier.title} (${tier.threshold_value.toLocaleString()})`}
              className={[
                'kb-tier-pip',
                tier.unlocked ? 'kb-tier-pip--unlocked' : '',
                isSelected ? 'kb-tier-pip--selected' : '',
              ]
                .filter(Boolean)
                .join(' ')}
              onClick={() => {
                setSelectedIndex(idx);
              }}
            >
              T{String(tier.tier)}
            </button>
          );
        })}
      </div>

      <div className="kb-trophy-progress-wrap">
        <div className="kb-trophy-progress-labels">
          <span>
            {series.current_value.toLocaleString()} / {targetThreshold.toLocaleString()}
          </span>
          <span data-testid={`series-remaining-${series.series_slug}`}>
            {nextLockedTier !== null && series.next_threshold !== null
              ? `${remainingToNext.toLocaleString()} more (${String(pctRounded)}%)`
              : `${String(pctRounded)}%`}
          </span>
        </div>
        <progress
          className="kb-trophy-progress"
          value={series.progress_pct}
          max={100}
          aria-label={`${activeTier.title} progress`}
        />
      </div>

      <div className="kb-trophy-card-footer">
        <span className="kb-trophy-unlock-meta">
          {activeTier.unlocked
            ? formatUnlockDate(activeTier.unlocked_at)
            : `Target: ${activeTier.threshold_value.toLocaleString()}`}
          {series.best_streak > 0 ? ` | Best streak: ${String(series.best_streak)}` : ''}
        </span>
        <button
          type="button"
          data-testid={`pin-toggle-${series.series_slug}`}
          className={`kb-trophy-pin-btn ${isPinned ? 'kb-trophy-pin-btn--pinned' : ''}`}
          aria-pressed={isPinned}
          disabled={pinnableId === null || (!isPinned && maxPinsReached) || isPinUpdating}
          title={
            pinnableId === null
              ? 'Unlock at least one tier to pin'
              : !isPinned && maxPinsReached
                ? 'Unpin a showcase badge first (max 3)'
                : isPinned
                  ? 'Remove from showcase'
                  : 'Pin to showcase'
          }
          onClick={() => {
            if (pinnableId !== null) {
              onTogglePin(pinnableId);
            }
          }}
        >
          {isPinned ? 'Pinned' : 'Pin'}
        </button>
      </div>
    </article>
  );
}

function SingleMilestoneCard({
  milestone,
  pinnedIds,
  maxPinsReached,
  isPinUpdating,
  onTogglePin,
  highlightedSlug,
}: CommonTrophyCardProps & { milestone: SingleMilestoneItem }): JSX.Element {
  const tooltipId = useId();
  const isPinned = pinnedIds.includes(milestone.achievement_id);
  const secretLocked = milestone.is_secret && !milestone.unlocked;
  const isHighlighted = highlightedSlug !== undefined && highlightedSlug === milestone.slug;
  const currentEarnedText = secretLocked
    ? 'Secret Meatloaf Milestone - keep exploring Kanban to unlock!'
    : milestone.unlocked
      ? `${milestone.title} earned: ${milestone.description}`
      : `${milestone.title} goal: ${milestone.description}`;

  return (
    <article
      id={milestone.slug}
      data-testid={`milestone-card-${milestone.slug}`}
      className={[
        'kb-trophy-card',
        `kb-trophy-card--rarity-${milestone.rarity}`,
        milestone.unlocked ? 'kb-trophy-card--unlocked' : 'kb-trophy-card--locked',
        isHighlighted ? 'kb-trophy-card--highlighted' : '',
      ]
        .filter(Boolean)
        .join(' ')}
    >
      <div className="kb-trophy-hover-zone" tabIndex={0} aria-describedby={tooltipId}>
        <div className="kb-trophy-card-top">
          <CardArtwork
            src={milestone.icon_asset_path}
            alt={milestone.title}
            rarity={milestone.rarity}
            caption={secretLocked ? 'Secret' : RARITY_LABELS[milestone.rarity]}
            locked={!milestone.unlocked}
            secretLocked={secretLocked}
          />
          <div className="kb-trophy-header-info">
            <div className="kb-trophy-badges-row">
              <span className={`kb-rarity-pill kb-rarity-pill--${milestone.rarity}`}>
                {RARITY_LABELS[milestone.rarity]}
              </span>
              {milestone.is_secret && <span className="kb-channel-pill">Secret</span>}
            </div>
            <h3 className="kb-trophy-title">{milestone.title}</h3>
            <p className="kb-trophy-desc">{milestone.description}</p>
          </div>
        </div>

        <div
          id={tooltipId}
          className="kb-trophy-hover-tooltip"
          role="tooltip"
          data-testid="trophy-hover-tooltip"
        >
          <span className="kb-trophy-tooltip-heading">{currentEarnedText}</span>
        </div>
      </div>

      <div className="kb-trophy-card-footer">
        <span className="kb-trophy-unlock-meta">
          {milestone.unlocked ? formatUnlockDate(milestone.unlocked_at) : 'Locked'}
        </span>
        <button
          type="button"
          data-testid={`pin-toggle-${milestone.slug}`}
          className={`kb-trophy-pin-btn ${isPinned ? 'kb-trophy-pin-btn--pinned' : ''}`}
          aria-pressed={isPinned}
          disabled={!milestone.unlocked || (!isPinned && maxPinsReached) || isPinUpdating}
          title={
            !milestone.unlocked
              ? 'Unlock this milestone to pin it'
              : !isPinned && maxPinsReached
                ? 'Unpin a showcase badge first (max 3)'
                : isPinned
                  ? 'Remove from showcase'
                  : 'Pin to showcase'
          }
          onClick={() => {
            onTogglePin(milestone.achievement_id);
          }}
        >
          {isPinned ? 'Pinned' : 'Pin'}
        </button>
      </div>
    </article>
  );
}

export function TrophyCard(props: TrophyCardProps): JSX.Element {
  if (props.kind === 'series') {
    return (
      <SeriesTrophyCard
        series={props.series}
        pinnedIds={props.pinnedIds}
        maxPinsReached={props.maxPinsReached}
        isPinUpdating={props.isPinUpdating}
        onTogglePin={props.onTogglePin}
        highlightedSlug={props.highlightedSlug}
      />
    );
  }

  return (
    <SingleMilestoneCard
      milestone={props.milestone}
      pinnedIds={props.pinnedIds}
      maxPinsReached={props.maxPinsReached}
      isPinUpdating={props.isPinUpdating}
      onTogglePin={props.onTogglePin}
      highlightedSlug={props.highlightedSlug}
    />
  );
}
