// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import { apiFetch } from '../../api/client';

export type AchievementRarity = 'common' | 'silver' | 'gold' | 'epic' | 'legendary';
export type AchievementToastMode = 'all' | 'rare_plus' | 'silent';
export type SeriesActorChannel = 'human' | 'agent_delegated' | 'all';

export interface AchievementTierProgress {
  achievement_id: string;
  slug: string;
  tier: number;
  title: string;
  description: string;
  rarity: AchievementRarity;
  threshold_value: number;
  unlocked: boolean;
  unlocked_at: string | null;
}

export interface SeriesProgressItem {
  series_slug: string;
  metric_key: string;
  actor_channel: SeriesActorChannel;
  category?: string;
  icon_asset_path: string;
  current_value: number;
  current_streak: number;
  best_streak: number;
  highest_unlocked_tier: number;
  next_threshold: number | null;
  progress_pct: number;
  tiers: AchievementTierProgress[];
}

export interface SingleMilestoneItem {
  achievement_id: string;
  slug: string;
  title: string;
  description: string;
  category: string;
  rarity: AchievementRarity;
  icon_asset_path: string;
  is_secret: boolean;
  unlocked: boolean;
  unlocked_at: string | null;
}

export interface AchievementsSummary {
  total_unlocked: number;
  total_available: number;
  treat_score: number;
  human_actions_total: number;
  agent_delegated_total: number;
  current_zero_defect_streak?: number;
  best_zero_defect_streak: number;
  achievement_toast_mode: AchievementToastMode;
  pinned_achievement_ids: string[];
  focus_mute_until?: string | null;
}

export interface UserAchievementsResponse {
  summary: AchievementsSummary;
  series_progress: SeriesProgressItem[];
  single_milestones: SingleMilestoneItem[];
}

export interface AchievementPreferencesPatch {
  achievement_toast_mode?: AchievementToastMode;
  pinned_achievement_ids?: string[];
  focus_mute_minutes?: number;
}

export async function fetchMyAchievements(): Promise<UserAchievementsResponse> {
  return (await apiFetch('GET', '/api/v1/users/me/achievements' as never)) as UserAchievementsResponse;
}

export async function updateAchievementPreferences(
  payload: AchievementPreferencesPatch,
): Promise<unknown> {
  return await apiFetch('PATCH', '/api/v1/users/me/preferences' as never, {
    body: JSON.stringify(payload),
    headers: { 'Content-Type': 'application/json' },
  });
}

export async function sendMascotBoop(): Promise<void> {
  await apiFetch('POST', '/api/v1/telemetry/metrics' as never, {
    body: JSON.stringify({
      events: [{ event_kind: 'mascot_boop' }],
    }),
    headers: { 'Content-Type': 'application/json' },
  });
}
