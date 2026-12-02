// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

/**
 * Shared TypeScript contracts for Meatloaf achievement telemetry beacons
 * and realtime unlock notifications (KAN-589).
 */

export type TelemetryEventKind =
  | 'full_read'
  | 'sparkle_accepted'
  | 'shortcut_used'
  | 'theme_dark'
  | 'mascot_boop';

export type TelemetryObjectKind = 'issue' | 'comment' | 'doc' | 'wiki';

export interface TelemetryEventPayload {
  readonly event_kind: TelemetryEventKind;
  readonly object_id?: string | undefined;
  readonly object_kind?: TelemetryObjectKind | undefined;
  readonly content_revision?: string | undefined;
  readonly dwell_ms?: number | undefined;
  readonly completion_id?: string | undefined;
  readonly shortcut_key?: string | undefined;
}

export type AchievementRarity =
  | 'common'
  | 'silver'
  | 'gold'
  | 'epic'
  | 'legendary';

export interface AchievementUnlockedPayload {
  readonly event: 'ACHIEVEMENT_UNLOCKED';
  readonly achievement_id: string;
  readonly slug: string;
  readonly series_slug?: string | null | undefined;
  readonly tier?: number | null | undefined;
  readonly title: string;
  readonly description: string;
  readonly rarity: AchievementRarity;
  readonly category: string;
  readonly icon_asset_path: string;
  readonly metric_key: string;
  readonly metric_value: number;
  readonly threshold_value: number;
  readonly unlocked_at: string;
  readonly silent: boolean;
}

export interface AchievementUnlockedEvent {
  readonly topic: 'notification.achievement_unlocked';
  readonly payload: AchievementUnlockedPayload;
}

const VALID_RARITIES: ReadonlySet<string> = new Set<AchievementRarity>([
  'common',
  'silver',
  'gold',
  'epic',
  'legendary',
]);

/**
 * Runtime type guard verifying incoming realtime achievement unlock payloads.
 */
export function isAchievementUnlockedPayload(
  value: unknown,
): value is AchievementUnlockedPayload {
  if (typeof value !== 'object' || value === null || Array.isArray(value)) {
    return false;
  }
  const rec = value as Record<string, unknown>;
  return (
    rec.event === 'ACHIEVEMENT_UNLOCKED' &&
    typeof rec.achievement_id === 'string' &&
    rec.achievement_id.length > 0 &&
    typeof rec.slug === 'string' &&
    rec.slug.length > 0 &&
    typeof rec.title === 'string' &&
    rec.title.length > 0 &&
    typeof rec.description === 'string' &&
    typeof rec.rarity === 'string' &&
    VALID_RARITIES.has(rec.rarity) &&
    typeof rec.category === 'string' &&
    typeof rec.icon_asset_path === 'string' &&
    typeof rec.metric_key === 'string' &&
    typeof rec.metric_value === 'number' &&
    typeof rec.threshold_value === 'number' &&
    typeof rec.unlocked_at === 'string' &&
    typeof rec.silent === 'boolean'
  );
}
