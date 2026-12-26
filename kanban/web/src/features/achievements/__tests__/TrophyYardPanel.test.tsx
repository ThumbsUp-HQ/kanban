// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import React from 'react';
import fs from 'node:fs';
import path from 'node:path';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor, act } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router';
import * as achApi from '../achievementsApi';
import * as personalApi from '../../settings/personalSettingsApi';
import * as authApi from '../../auth/authApi';
import * as clientModule from '../../../api/client';
import { TrophyCard } from '../TrophyCard';
import { TrophyYardPanel } from '../TrophyYardPanel';
import { PersonalSettingsPage } from '../../settings/PersonalSettingsPage';
import {
  clearSilentUnread,
  getSilentUnreadSnapshot,
  incrementSilentUnread,
} from '../silentUnreadStore';

vi.mock('../../settings/personalSettingsApi');
vi.mock('../../auth/authApi');

const SERIES_1: achApi.SeriesProgressItem = {
  series_slug: 'sniff-test-reader',
  metric_key: 'view.full_read.any',
  actor_channel: 'human',
  category: 'reading',
  icon_asset_path: '/assets/meatloaf/02-sniff-test-reader.webp',
  current_value: 75,
  current_streak: 0,
  best_streak: 0,
  highest_unlocked_tier: 2,
  next_threshold: 100,
  progress_pct: 75.0,
  tiers: [
    {
      achievement_id: 'tier-sniff-1',
      slug: 'sniff-test-reader-t1',
      tier: 1,
      title: 'First Read',
      description: 'Read 1 item',
      rarity: 'common',
      threshold_value: 1,
      unlocked: true,
      unlocked_at: '2026-12-01T10:00:00Z',
    },
    {
      achievement_id: 'tier-sniff-2',
      slug: 'sniff-test-reader-t2',
      tier: 2,
      title: 'Keen Reader',
      description: 'Read 50 items',
      rarity: 'silver',
      threshold_value: 50,
      unlocked: true,
      unlocked_at: '2026-12-01T11:00:00Z',
    },
    {
      achievement_id: 'tier-sniff-3',
      slug: 'sniff-test-reader-t3',
      tier: 3,
      title: '???',
      description: 'Locked tier - keep progressing to reveal and unlock!',
      rarity: 'gold',
      threshold_value: 100,
      unlocked: false,
      unlocked_at: null,
    },
    {
      achievement_id: 'tier-sniff-4',
      slug: 'sniff-test-reader-t4',
      tier: 4,
      title: '???',
      description: 'Locked tier - keep progressing to reveal and unlock!',
      rarity: 'epic',
      threshold_value: 500,
      unlocked: false,
      unlocked_at: null,
    },
    {
      achievement_id: 'tier-sniff-5',
      slug: 'sniff-test-reader-t5',
      tier: 5,
      title: '???',
      description: 'Locked tier - keep progressing to reveal and unlock!',
      rarity: 'legendary',
      threshold_value: 1500,
      unlocked: false,
      unlocked_at: null,
    },
  ],
};

const SERIES_STREAK_LOCKED: achApi.SeriesProgressItem = {
  series_slug: 'belly-up-bliss-streak',
  metric_key: 'quality.zero_defect_streak',
  actor_channel: 'all',
  category: 'quality',
  icon_asset_path: '/assets/meatloaf/11-belly-up-bliss-streak.webp',
  current_value: 0,
  current_streak: 0,
  best_streak: 0,
  highest_unlocked_tier: 0,
  next_threshold: 1,
  progress_pct: 0,
  tiers: [
    {
      achievement_id: 'tier-streak-1',
      slug: 'belly-up-bliss-streak-t1',
      tier: 1,
      title: 'Clean Pass',
      description: '1 clean gate pass',
      rarity: 'common',
      threshold_value: 1,
      unlocked: false,
      unlocked_at: null,
    },
    {
      achievement_id: 'tier-streak-2',
      slug: 'belly-up-bliss-streak-t2',
      tier: 2,
      title: 'Flawless Ten',
      description: '10 clean gates in a row',
      rarity: 'silver',
      threshold_value: 10,
      unlocked: false,
      unlocked_at: null,
    },
  ],
};

const SERIES_COMPLETED: achApi.SeriesProgressItem = {
  series_slug: 'puppy-wrangler-commander',
  metric_key: 'agent.delegated.create',
  actor_channel: 'agent_delegated',
  category: 'agentic',
  icon_asset_path: '/assets/meatloaf/06-puppy-wrangler-commander.webp',
  current_value: 10000,
  current_streak: 5,
  best_streak: 14,
  highest_unlocked_tier: 5,
  next_threshold: null,
  progress_pct: 100,
  tiers: [
    {
      achievement_id: 'tier-agent-5',
      slug: 'puppy-wrangler-commander-t5',
      tier: 5,
      title: 'Autonomous Empire',
      description: '10000 agent creations',
      rarity: 'legendary',
      threshold_value: 10000,
      unlocked: true,
      unlocked_at: '2026-12-01T12:00:00Z',
    },
  ],
};

const SINGLE_UNLOCKED: achApi.SingleMilestoneItem = {
  achievement_id: 'single-first-thrill',
  slug: 'first-kanban-thrill',
  title: 'First Kanban Thrill',
  description: 'First card drag or board action',
  category: 'onboarding',
  rarity: 'common',
  icon_asset_path: '/assets/meatloaf/01-first-kanban-thrill.webp',
  is_secret: false,
  unlocked: true,
  unlocked_at: '2026-12-01T09:00:00Z',
};

const SINGLE_SECRET_LOCKED: achApi.SingleMilestoneItem = {
  achievement_id: 'single-boop-5',
  slug: 'meatloaf-nose-boop',
  title: '???',
  description: 'Secret Milestone - keep exploring Kanban to unlock!',
  category: 'secret',
  rarity: 'common',
  icon_asset_path: '/assets/meatloaf/28-meatloaf-nose-boop.webp',
  is_secret: true,
  unlocked: false,
  unlocked_at: null,
};

const SINGLE_EPIC_UNLOCKED: achApi.SingleMilestoneItem = {
  achievement_id: 'single-ironclad',
  slug: 'ironclad-vault-bone',
  title: 'Hardware Vault',
  description: 'Register a Passkey and elevate to AAL2',
  category: 'security',
  rarity: 'epic',
  icon_asset_path: '/assets/meatloaf/16-ironclad-vault-bone.webp',
  is_secret: false,
  unlocked: true,
  unlocked_at: '2026-12-01T08:00:00Z',
};

function makeResponse(
  overrides?: Partial<achApi.AchievementsSummary>,
): achApi.UserAchievementsResponse {
  return {
    summary: {
      total_unlocked: 5,
      total_available: 76,
      treat_score: 395,
      human_actions_total: 120,
      agent_delegated_total: 42,
      current_zero_defect_streak: 2,
      best_zero_defect_streak: 14,
      achievement_toast_mode: 'all',
      pinned_achievement_ids: ['tier-sniff-2', 'single-first-thrill'],
      ...overrides,
    },
    series_progress: [SERIES_1, SERIES_STREAK_LOCKED, SERIES_COMPLETED],
    single_milestones: [SINGLE_UNLOCKED, SINGLE_SECRET_LOCKED, SINGLE_EPIC_UNLOCKED],
  };
}

describe('achievementsApi', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it('calls fetchMyAchievements, updateAchievementPreferences, and sendMascotBoop via apiFetch', async () => {
    const payload = makeResponse();
    const spy = vi
      .spyOn(clientModule, 'apiFetch')
      .mockResolvedValueOnce(payload)
      .mockResolvedValueOnce({ achievement_toast_mode: 'silent' })
      .mockResolvedValueOnce(undefined);

    const fetched = await achApi.fetchMyAchievements();
    expect(fetched).toEqual(payload);
    expect(spy).toHaveBeenNthCalledWith(1, 'GET', '/api/v1/users/me/achievements');

    await achApi.updateAchievementPreferences({ achievement_toast_mode: 'silent' });
    expect(spy).toHaveBeenNthCalledWith(2, 'PATCH', '/api/v1/users/me/preferences', {
      body: JSON.stringify({ achievement_toast_mode: 'silent' }),
      headers: { 'Content-Type': 'application/json' },
    });

    await achApi.sendMascotBoop();
    expect(spy).toHaveBeenNthCalledWith(3, 'POST', '/api/v1/telemetry/metrics', {
      body: JSON.stringify({ events: [{ event_kind: 'mascot_boop' }] }),
      headers: { 'Content-Type': 'application/json' },
    });
  });
});

describe('TrophyYardPanel & PersonalSettingsPage Tabs (KAN-590)', () => {
  let queryClient: QueryClient;

  beforeEach(() => {
    vi.restoreAllMocks();
    queryClient = new QueryClient({
      defaultOptions: {
        queries: { retry: false },
      },
    });
    vi.mocked(personalApi.fetchMyProfile).mockResolvedValue({
      principal_id: 'u-1',
      display_name: 'Alice',
      username: 'alice',
      email: 'alice@example.com',
      timezone: 'UTC',
      avatar_url: null,
      is_server_admin: false,
    });
    vi.mocked(personalApi.fetchMfaStatus).mockResolvedValue({
      totp_enabled: false,
      passkeys_count: 0,
      recovery_codes_remaining: 0,
    });
    vi.mocked(personalApi.fetchPasskeys).mockResolvedValue([]);
    vi.mocked(personalApi.fetchExternalIdentities).mockResolvedValue([]);
    vi.mocked(personalApi.fetchUserPreferences).mockResolvedValue({
      principal_id: 'u-1',
      workspace_id: 'ws-1',
      agent_onboarding_prefs: {
        scope: 'local_only',
        execution_mode: 'swarm',
        model_strategy: 'quota_sipping_flash',
        qa_rigor: 'strict_forensic',
        custom_notes: '',
      },
    });
    vi.mocked(authApi.fetchAuthCards).mockResolvedValue({ cards: [] });
  });

  it('renders Achievement Summary, 3-slot pinned showcase, zero tier-pips/spoilers, secret masking, and zero inline styles', async () => {
    const scrollIntoViewMock = vi.fn();
    Object.defineProperty(HTMLElement.prototype, 'scrollIntoView', {
      configurable: true,
      value: scrollIntoViewMock,
    });
    vi.spyOn(achApi, 'fetchMyAchievements').mockResolvedValue(makeResponse());

    const { container } = render(
      <QueryClientProvider client={queryClient}>
        <TrophyYardPanel highlightedSlug="sniff-test-reader-t2" />
      </QueryClientProvider>,
    );

    await waitFor(() => {
      expect(screen.getByTestId('trophy-yard-panel')).toBeDefined();
    });
    expect(scrollIntoViewMock).toHaveBeenCalled();

    // Achievement Summary headers and stats
    const summaryCard = screen.getByTestId('meatloaf-trainer-card');
    expect(summaryCard.textContent).toContain('Achievement Summary');
    expect(summaryCard.textContent).toContain('Achievement Score');
    expect(summaryCard.textContent).toContain(
      'Unlock progressive achievement badges and rare milestones across human and agent workflows.',
    );
    expect(summaryCard.textContent).not.toContain('Meatloaf Trainer Card');
    expect(summaryCard.textContent).not.toContain('Treat Score');
    expect(summaryCard.textContent).not.toContain('5-tier');
    expect(screen.getByTestId('series-progress-section').textContent).toContain('Progressive Series');
    expect(screen.getByTestId('trainer-treat-score').textContent).toBe('395');
    expect(screen.getByTestId('trainer-human-actions').textContent).toBe('120');
    expect(screen.getByTestId('trainer-agent-actions').textContent).toBe('42');
    expect(screen.getByTestId('trainer-current-streak').textContent).toBe('2');
    expect(screen.getByTestId('trainer-best-streak').textContent).toBe('14');

    // 3 pinned showcase slots: 2 filled (with colored rarity borders), 1 empty
    expect(screen.getByTestId('pinned-slot-0').textContent).toContain('Keen Reader');
    expect(screen.getByTestId('pinned-slot-0').className).toContain('kb-pinned-slot--silver');
    expect(screen.getByTestId('pinned-slot-1').textContent).toContain('First Kanban Thrill');
    expect(screen.getByTestId('pinned-slot-1').className).toContain('kb-pinned-slot--common');
    expect(screen.getByTestId('pinned-slot-2').textContent).toContain('Empty Showcase Slot');

    // Always binds directly to highest unlocked tier (tier 2 Keen Reader) with zero T1..T5 pip buttons
    const sniffCard = screen.getByTestId('series-card-sniff-test-reader');
    expect(sniffCard.className).toContain('kb-trophy-card--highlighted');
    expect(sniffCard.className).toContain('kb-trophy-card--rarity-silver');
    expect(sniffCard.textContent).toContain('Keen Reader');
    expect(screen.queryByTestId('tier-pips-sniff-test-reader')).toBeNull();
    expect(screen.queryByTestId('tier-pip-sniff-test-reader-1')).toBeNull();
    expect(sniffCard.querySelector('.kb-tier-pips')).toBeNull();
    expect(sniffCard.textContent).not.toContain('Tier 2');
    expect(sniffCard.textContent).not.toContain('Tier 3');
    expect(sniffCard.querySelector('.meatloaf-card__nameplate')?.textContent).toBe('Silver');
    expect(document.getElementById('sniff-test-reader-t3')).toBeNull();

    const sniffHoverZone = sniffCard.querySelector('.kb-trophy-hover-zone');
    expect(sniffHoverZone?.getAttribute('title')).toBeNull();
    const sniffTooltip = sniffCard.querySelector('[data-testid="trophy-hover-tooltip"]');
    expect(sniffTooltip).not.toBeNull();
    expect(sniffHoverZone?.getAttribute('aria-describedby')).toBe(sniffTooltip?.getAttribute('id'));
    expect(sniffTooltip?.textContent).toContain('Keen Reader: Read 50 items');
    expect(sniffTooltip?.textContent).toContain('Previously earned: First Read');
    expect(sniffTooltip?.textContent).not.toContain('Tier 2');
    expect(sniffTooltip?.textContent).not.toContain('T1 ');

    // Native <progress> element rendered without inline style attributes
    const progressEl = sniffCard.querySelector('progress');
    expect(progressEl).not.toBeNull();
    expect(progressEl?.getAttribute('value')).toBe('75');
    expect(container.querySelectorAll('[style]').length).toBe(0);

    // Unearned series and locked milestones are hidden from TrophyYardPanel (KAN-599)
    expect(screen.queryByTestId('series-card-belly-up-bliss-streak')).toBeNull();
    expect(screen.queryByTestId('milestone-card-meatloaf-nose-boop')).toBeNull();
    expect(screen.queryByTestId('filter-category-quality')).toBeNull();
    expect(screen.queryByTestId('filter-category-secret')).toBeNull();

    // Unlocked single milestone has no native title on hover zone and links aria-describedby
    const unlockedSingle = screen.getByTestId('milestone-card-first-kanban-thrill');
    const singleHoverZone = unlockedSingle.querySelector('.kb-trophy-hover-zone');
    const singleTooltip = unlockedSingle.querySelector('[data-testid="trophy-hover-tooltip"]');
    expect(singleHoverZone?.getAttribute('title')).toBeNull();
    expect(singleHoverZone?.getAttribute('aria-describedby')).toBe(
      singleTooltip?.getAttribute('id'),
    );

    // Epic and legendary colored card borders rendered on unlocked trophies (10k scale)
    expect(screen.getByTestId('milestone-card-ironclad-vault-bone').className).toContain(
      'kb-trophy-card--rarity-epic',
    );
    const wranglerCard = screen.getByTestId('series-card-puppy-wrangler-commander');
    expect(wranglerCard.className).toContain('kb-trophy-card--rarity-legendary');
    expect(wranglerCard.textContent).toContain('10,000 / 10,000');
  });

  it('triggers 5-click Meatloaf boop within 10s and refreshes myAchievements', async () => {
    const fetchSpy = vi.spyOn(achApi, 'fetchMyAchievements').mockResolvedValue(makeResponse());
    const boopSpy = vi.spyOn(achApi, 'sendMascotBoop').mockResolvedValue(undefined);
    let fakeNow = 1_000_000;
    vi.spyOn(Date, 'now').mockImplementation(() => fakeNow);

    render(
      <QueryClientProvider client={queryClient}>
        <TrophyYardPanel />
      </QueryClientProvider>,
    );

    await waitFor(() => {
      expect(screen.getByTestId('meatloaf-boop-btn')).toBeDefined();
    });

    const boopBtn = screen.getByTestId('meatloaf-boop-btn');
    for (let i = 0; i < 5; i += 1) {
      fakeNow += 1000;
      fireEvent.click(boopBtn);
    }

    await waitFor(() => {
      expect(boopSpy).toHaveBeenCalledTimes(5);
      expect(fetchSpy).toHaveBeenCalledTimes(2);
    });
    expect(screen.getByTestId('meatloaf-trainer-card').textContent).toContain(
      'Meatloaf loved that!',
    );
  });

  it('triggers Meatloaf boop when 20 clicks occur within 60s even if <= 4 per 10s window', async () => {
    const fetchSpy = vi.spyOn(achApi, 'fetchMyAchievements').mockResolvedValue(makeResponse());
    const boopSpy = vi.spyOn(achApi, 'sendMascotBoop').mockResolvedValue(undefined);
    let fakeNow = 2_000_000;
    vi.spyOn(Date, 'now').mockImplementation(() => fakeNow);

    render(
      <QueryClientProvider client={queryClient}>
        <TrophyYardPanel />
      </QueryClientProvider>,
    );

    await waitFor(() => {
      expect(screen.getByTestId('meatloaf-boop-btn')).toBeDefined();
    });

    const boopBtn = screen.getByTestId('meatloaf-boop-btn');
    // 19 clicks spaced 2.6s apart (49.4s total): max 4 clicks in any 10s window -> no unlock yet
    for (let i = 0; i < 19; i += 1) {
      fakeNow += 2600;
      fireEvent.click(boopBtn);
    }
    expect(screen.getByTestId('meatloaf-trainer-card').textContent).not.toContain(
      'Meatloaf loved that!',
    );
    expect(fetchSpy).toHaveBeenCalledTimes(1);

    // 20th click at 52.0s (<= 60s window) -> unlocks!
    fakeNow += 2600;
    fireEvent.click(boopBtn);

    await waitFor(() => {
      expect(boopSpy).toHaveBeenCalledTimes(20);
      expect(fetchSpy).toHaveBeenCalledTimes(2);
    });
    expect(screen.getByTestId('meatloaf-trainer-card').textContent).toContain(
      'Meatloaf loved that!',
    );
  });

  it('does NOT unlock Meatloaf boop for 5 slow clicks spaced 3s apart (12s span)', async () => {
    const fetchSpy = vi.spyOn(achApi, 'fetchMyAchievements').mockResolvedValue(makeResponse());
    const boopSpy = vi.spyOn(achApi, 'sendMascotBoop').mockResolvedValue(undefined);
    let fakeNow = 3_000_000;
    vi.spyOn(Date, 'now').mockImplementation(() => fakeNow);

    render(
      <QueryClientProvider client={queryClient}>
        <TrophyYardPanel />
      </QueryClientProvider>,
    );

    await waitFor(() => {
      expect(screen.getByTestId('meatloaf-boop-btn')).toBeDefined();
    });

    const boopBtn = screen.getByTestId('meatloaf-boop-btn');
    for (let i = 0; i < 5; i += 1) {
      fireEvent.click(boopBtn);
      fakeNow += 3000;
    }

    await waitFor(() => {
      expect(boopSpy).toHaveBeenCalledTimes(5);
    });
    expect(fetchSpy).toHaveBeenCalledTimes(1);
    expect(screen.getByTestId('meatloaf-trainer-card').textContent).not.toContain(
      'Meatloaf loved that!',
    );
    expect(screen.getByTestId('meatloaf-trainer-card').textContent).toContain('4/5 in 10s');
  });

  it('updates toast mode and pins/unpins badges with 3-slot limit enforcement', async () => {
    vi.spyOn(achApi, 'fetchMyAchievements').mockResolvedValue(makeResponse());
    const prefSpy = vi
      .spyOn(achApi, 'updateAchievementPreferences')
      .mockResolvedValue({ achievement_toast_mode: 'rare_plus' });

    render(
      <QueryClientProvider client={queryClient}>
        <TrophyYardPanel />
      </QueryClientProvider>,
    );

    await waitFor(() => {
      expect(screen.getByTestId('toast-mode-rare_plus')).toBeDefined();
    });

    fireEvent.click(screen.getByTestId('toast-mode-rare_plus'));
    await waitFor(() => {
      expect(prefSpy).toHaveBeenCalledWith({ achievement_toast_mode: 'rare_plus' });
    });

    // Pin 3rd unlocked badge (ironclad-vault-bone) and toggle pin on series card
    fireEvent.click(screen.getByTestId('pin-toggle-ironclad-vault-bone'));
    await waitFor(() => {
      expect(prefSpy).toHaveBeenCalledWith({
        pinned_achievement_ids: ['tier-sniff-2', 'single-first-thrill', 'single-ironclad'],
      });
    });

    // Remaining count displayed on series card (next_threshold 100 - current_value 75 = 25 more)
    expect(screen.getByTestId('series-remaining-sniff-test-reader').textContent).toBe(
      '25 more (75%)',
    );

    // 1h Focus Mute button toggles focus_mute_minutes: 60
    fireEvent.click(screen.getByTestId('focus-mute-btn'));
    await waitFor(() => {
      expect(prefSpy).toHaveBeenCalledWith({ focus_mute_minutes: 60 });
    });

    fireEvent.click(screen.getByTestId('pin-toggle-sniff-test-reader'));
    await waitFor(() => {
      expect(prefSpy).toHaveBeenCalledWith({
        pinned_achievement_ids: ['single-first-thrill'],
      });
    });

    // Unpin from showcase slot 0
    fireEvent.click(screen.getByTestId('unpin-slot-0'));
    await waitFor(() => {
      expect(prefSpy).toHaveBeenCalledWith({
        pinned_achievement_ids: ['single-first-thrill'],
      });
    });
  });

  it('handles edge cases: invalid unlock dates, unknown pinned IDs, empty series tiers, and category All chip', async () => {
    const edgeResp: achApi.UserAchievementsResponse = {
      ...makeResponse({ pinned_achievement_ids: ['non-existent-id'] }),
      series_progress: [
        ...makeResponse().series_progress,
        {
          series_slug: 'empty-series',
          metric_key: 'empty.metric',
          actor_channel: 'all',
          icon_asset_path: '/assets/meatloaf/02-sniff-test-reader.webp',
          current_value: 0,
          current_streak: 0,
          best_streak: 0,
          highest_unlocked_tier: 1,
          next_threshold: 1,
          progress_pct: 0,
          tiers: [],
        },
        {
          ...SERIES_STREAK_LOCKED,
          series_slug: 'tier-array-unlocked-only',
          highest_unlocked_tier: 0,
          tiers: [
            {
              achievement_id: 'tier-streak-only-1',
              slug: 'belly-up-bliss-streak-only-t1',
              tier: 1,
              title: 'Clean Pass',
              description: '1 clean gate pass',
              rarity: 'common',
              threshold_value: 1,
              unlocked: true,
              unlocked_at: '2026-12-01T10:00:00Z',
            },
          ],
        },
      ],
      single_milestones: [
        {
          ...SINGLE_UNLOCKED,
          unlocked_at: 'custom-date-text',
        },
        SINGLE_SECRET_LOCKED,
      ],
    };
    vi.spyOn(achApi, 'fetchMyAchievements').mockResolvedValue(edgeResp);

    render(
      <QueryClientProvider client={queryClient}>
        <TrophyYardPanel />
      </QueryClientProvider>,
    );

    await waitFor(() => {
      expect(screen.getByTestId('trophy-yard-panel')).toBeDefined();
    });

    expect(screen.getByTestId('pinned-slot-0').textContent).toContain('Empty Showcase Slot');
    expect(screen.getByTestId('series-card-empty-series')).toBeDefined();
    expect(screen.getByTestId('series-card-tier-array-unlocked-only')).toBeDefined();
    expect(screen.getByTestId('milestone-card-first-kanban-thrill').textContent).toContain(
      'Unlocked custom-date-text',
    );

    fireEvent.click(screen.getByTestId('filter-category-reading'));
    fireEvent.click(screen.getByTestId('filter-category-all'));
    expect(screen.getByTestId('milestone-card-first-kanban-thrill')).toBeDefined();
  });

  it('filters unlocked badges by status and category chips and handles reset + error retry', async () => {
    const fetchSpy = vi
      .spyOn(achApi, 'fetchMyAchievements')
      .mockRejectedValueOnce('raw non-error rejection')
      .mockResolvedValue(makeResponse());

    render(
      <QueryClientProvider client={queryClient}>
        <TrophyYardPanel />
      </QueryClientProvider>,
    );

    await waitFor(() => {
      expect(screen.getByTestId('trophy-yard-error')).toBeDefined();
    });
    expect(screen.getByTestId('trophy-yard-error').textContent).toContain(
      'Unable to load Trophy Yard achievements.',
    );

    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    await waitFor(() => {
      expect(screen.getByTestId('trophy-yard-panel')).toBeDefined();
    });
    expect(fetchSpy).toHaveBeenCalledTimes(2);

    // Unearned badges are always excluded from TrophyYardPanel
    expect(screen.queryByTestId('series-card-belly-up-bliss-streak')).toBeNull();
    expect(screen.queryByTestId('milestone-card-meatloaf-nose-boop')).toBeNull();

    // Filter status = completed -> hides climbing series (sniff-test-reader), shows maxed series & milestones
    fireEvent.click(screen.getByTestId('filter-status-completed'));
    expect(screen.queryByTestId('series-card-sniff-test-reader')).toBeNull();
    expect(screen.getByTestId('series-card-puppy-wrangler-commander')).toBeDefined();
    expect(screen.getByTestId('milestone-card-first-kanban-thrill')).toBeDefined();

    // Filter status = in_progress -> shows climbing unlocked series only
    fireEvent.click(screen.getByTestId('filter-status-in_progress'));
    expect(screen.getByTestId('series-card-sniff-test-reader')).toBeDefined();
    expect(screen.queryByTestId('series-card-puppy-wrangler-commander')).toBeNull();
    expect(screen.queryByTestId('milestone-card-first-kanban-thrill')).toBeNull();

    // Filter status = in_progress + category = onboarding -> empty state + reset
    fireEvent.click(screen.getByTestId('filter-category-onboarding'));
    expect(screen.getByTestId('trophy-empty-filter')).toBeDefined();

    fireEvent.click(screen.getByRole('button', { name: 'Reset Filters' }));
    expect(screen.getByTestId('series-card-sniff-test-reader')).toBeDefined();
    expect(screen.getByTestId('milestone-card-first-kanban-thrill')).toBeDefined();
  });

  it('renders friendly empty state when zero badges are unlocked', async () => {
    vi.spyOn(achApi, 'fetchMyAchievements').mockResolvedValue({
      ...makeResponse({ total_unlocked: 0, pinned_achievement_ids: [] }),
      series_progress: [SERIES_STREAK_LOCKED],
      single_milestones: [SINGLE_SECRET_LOCKED],
    });

    render(
      <QueryClientProvider client={queryClient}>
        <TrophyYardPanel />
      </QueryClientProvider>,
    );

    await waitFor(() => {
      expect(screen.getByTestId('trophy-empty-unlocked')).toBeDefined();
    });
    expect(screen.getByTestId('trophy-empty-unlocked').textContent).toContain(
      'No badges unlocked yet',
    );
    expect(screen.getByTestId('trophy-empty-unlocked').textContent).toContain('👍kanban');
    expect(screen.queryByTestId('trophy-filters')).toBeNull();
  });

  it('renders standalone locked TrophyCard variants cleanly and keeps hover tooltip positioned above', () => {
    const onTogglePin = vi.fn();
    render(
      <>
        <TrophyCard
          kind="series"
          series={SERIES_STREAK_LOCKED}
          pinnedIds={[]}
          maxPinsReached={false}
          isPinUpdating={false}
          onTogglePin={onTogglePin}
        />
        <TrophyCard
          kind="single"
          milestone={SINGLE_SECRET_LOCKED}
          pinnedIds={[]}
          maxPinsReached={false}
          isPinUpdating={false}
          onTogglePin={onTogglePin}
        />
      </>,
    );

    const secretCard = screen.getByTestId('milestone-card-meatloaf-nose-boop');
    expect(secretCard.textContent).toContain('???');
    expect(secretCard.querySelector('[data-testid="trophy-hover-tooltip"]')?.textContent).toBe(
      'Secret Milestone - keep exploring Kanban to unlock!',
    );

    const lockedSeries = screen.getByTestId('series-card-belly-up-bliss-streak');
    expect(lockedSeries.querySelector('.kb-trophy-hover-zone')?.getAttribute('title')).toBeNull();
    expect(lockedSeries.querySelector('.kb-tier-pips')).toBeNull();

    const cssPath = path.resolve(__dirname, '..', 'TrophyYard.css');
    const css = fs.readFileSync(cssPath, 'utf-8');
    expect(css).not.toContain('.kb-tier-pips');
    expect(css).not.toContain('.kb-tier-pip');
    expect(css).toContain('bottom: calc(100% + 8px);');
    expect(css).toContain('top: auto;');
    expect(css).toContain('background-color: var(--surface-overlay, #ffffff);');
    expect(css).toContain("[data-theme='dark'] .kb-trophy-hover-tooltip");
    expect(css).toContain(":root:not([data-theme='light']) .kb-trophy-hover-tooltip");
    expect(css).toContain('@media (max-width: 767px), (pointer: coarse)');
    expect(css).toContain('min-height: var(--tap-min, 44px);');
    expect(css).toContain('.kb-trophy-hover-zone:hover .kb-trophy-hover-tooltip');
    expect(css).toContain('.kb-trophy-hover-zone:focus-visible .kb-trophy-hover-tooltip');
    expect(css).not.toContain('.kb-trophy-card:hover .kb-trophy-hover-tooltip');
    expect(css).not.toContain('.kb-trophy-card:focus-within .kb-trophy-hover-tooltip');

    const settingsCssPath = path.resolve(__dirname, '..', '..', 'settings', 'PersonalSettingsPage.css');
    const settingsCss = fs.readFileSync(settingsCssPath, 'utf-8');
    expect(settingsCss).toContain('@media (max-width: 767px)');
    expect(settingsCss).toContain('padding: 16px;');
  });

  it('integrates Profile & Security and Trophy Yard tabs in PersonalSettingsPage via ?tab=achievements#slug', async () => {
    vi.spyOn(achApi, 'fetchMyAchievements').mockResolvedValue(makeResponse());

    render(
      <QueryClientProvider client={queryClient}>
        <MemoryRouter initialEntries={['/settings/profile?tab=achievements#first-kanban-thrill']}>
          <PersonalSettingsPage />
        </MemoryRouter>
      </QueryClientProvider>,
    );

    await waitFor(() => {
      expect(screen.getByTestId('trophy-yard-panel')).toBeDefined();
    });

    expect(screen.getByTestId('tab-achievements').getAttribute('aria-selected')).toBe('true');
    expect(screen.getByTestId('tab-profile').getAttribute('aria-selected')).toBe('false');
    expect(screen.getByTestId('milestone-card-first-kanban-thrill').className).toContain(
      'kb-trophy-card--highlighted',
    );

    // Switch back to Profile & Security tab, receive a silent badge dot, then return to clear it
    fireEvent.click(screen.getByTestId('tab-profile'));
    await waitFor(() => {
      expect(screen.getByTestId('display-name-input')).toBeDefined();
    });
    expect(screen.getByTestId('tab-profile').getAttribute('aria-selected')).toBe('true');

    act(() => {
      incrementSilentUnread();
    });
    await waitFor(() => {
      expect(screen.getByTestId('trophy-silent-dot')).toBeDefined();
    });
    expect(getSilentUnreadSnapshot()).toBe(1);

    // Switch to Trophy Yard tab again -> clears silent unread badge dot
    fireEvent.click(screen.getByTestId('tab-achievements'));
    await waitFor(() => {
      expect(screen.getByTestId('trophy-yard-panel')).toBeDefined();
      expect(screen.queryByTestId('trophy-silent-dot')).toBeNull();
    });
    expect(getSilentUnreadSnapshot()).toBe(0);
    act(() => {
      clearSilentUnread();
    });
  });

  it('toggles 1h Focus Mute off when already muted', async () => {
    const futureIso = new Date(Date.now() + 3_600_000).toISOString();
    vi.spyOn(achApi, 'fetchMyAchievements').mockResolvedValue(
      makeResponse({ focus_mute_until: futureIso }),
    );
    const prefSpy = vi
      .spyOn(achApi, 'updateAchievementPreferences')
      .mockResolvedValue({ focus_mute_until: null });

    render(
      <QueryClientProvider client={queryClient}>
        <TrophyYardPanel />
      </QueryClientProvider>,
    );

    await waitFor(() => {
      expect(screen.getByTestId('focus-mute-btn').textContent).toBe('Focus Muted (1h)');
    });
    expect(screen.getByTestId('focus-mute-btn').getAttribute('aria-pressed')).toBe('true');

    fireEvent.click(screen.getByTestId('focus-mute-btn'));
    await waitFor(() => {
      expect(prefSpy).toHaveBeenCalledWith({ focus_mute_minutes: 0 });
    });
  });

  it('surfaces preference mutation errors cleanly on TrophyYardPanel', async () => {
    vi.spyOn(achApi, 'fetchMyAchievements').mockResolvedValue(makeResponse());
    vi.spyOn(achApi, 'updateAchievementPreferences').mockRejectedValue(
      new Error('Cannot pin more than 3 badges'),
    );

    render(
      <QueryClientProvider client={queryClient}>
        <TrophyYardPanel />
      </QueryClientProvider>,
    );

    await waitFor(() => {
      expect(screen.getByTestId('toast-mode-silent')).toBeDefined();
    });

    fireEvent.click(screen.getByTestId('toast-mode-silent'));
    await waitFor(() => {
      expect(screen.getByTestId('trophy-yard-pref-error').textContent).toContain(
        'Cannot pin more than 3 badges',
      );
    });

    fireEvent.click(screen.getByRole('button', { name: 'Dismiss' }));
    expect(screen.queryByTestId('trophy-yard-pref-error')).toBeNull();
  });

  it('renders active vs best streak KPI tile and unlocked belly-up-bliss-streak card parity (KAN-889)', async () => {
    const tier1 = SERIES_STREAK_LOCKED.tiers[0];
    const tier2 = SERIES_STREAK_LOCKED.tiers[1];
    if (!tier1 || !tier2) {
      throw new Error('Expected streak tiers');
    }
    const unlockedStreakSeries: achApi.SeriesProgressItem = {
      ...SERIES_STREAK_LOCKED,
      current_value: 3,
      current_streak: 2,
      best_streak: 3,
      highest_unlocked_tier: 1,
      next_threshold: 10,
      progress_pct: 30.0,
      tiers: [
        {
          ...tier1,
          unlocked: true,
          unlocked_at: '2026-12-25T12:00:00Z',
        },
        tier2,
      ],
    };

    vi.spyOn(achApi, 'fetchMyAchievements').mockResolvedValue({
      ...makeResponse({
        current_zero_defect_streak: 2,
        best_zero_defect_streak: 3,
      }),
      series_progress: [SERIES_1, unlockedStreakSeries],
    });

    const { container } = render(
      <QueryClientProvider client={queryClient}>
        <TrophyYardPanel />
      </QueryClientProvider>,
    );

    await waitFor(() => {
      expect(screen.getByTestId('series-card-belly-up-bliss-streak')).toBeDefined();
    });

    expect(screen.getByTestId('trainer-current-streak').textContent).toBe('2');
    expect(screen.getByTestId('trainer-best-streak').textContent).toBe('3');
    const streakCard = screen.getByTestId('series-card-belly-up-bliss-streak');
    expect(streakCard.textContent).toContain('3 / 10');
    expect(streakCard.textContent).toContain('7 more (30%)');
    expect(streakCard.textContent).toContain('Active: 2 | Best: 3');
    expect(container.querySelectorAll('[style]').length).toBe(0);

    // Fallback when current_zero_defect_streak is omitted by older server payloads
    const qc2 = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const legacyResp = makeResponse({ best_zero_defect_streak: 5 });
    const legacySummary: achApi.AchievementsSummary = {
      total_unlocked: legacyResp.summary.total_unlocked,
      total_available: legacyResp.summary.total_available,
      treat_score: legacyResp.summary.treat_score,
      human_actions_total: legacyResp.summary.human_actions_total,
      agent_delegated_total: legacyResp.summary.agent_delegated_total,
      best_zero_defect_streak: legacyResp.summary.best_zero_defect_streak,
      achievement_toast_mode: legacyResp.summary.achievement_toast_mode,
      pinned_achievement_ids: legacyResp.summary.pinned_achievement_ids,
    };
    vi.spyOn(achApi, 'fetchMyAchievements').mockResolvedValue({
      ...legacyResp,
      summary: legacySummary,
    });
    render(
      <QueryClientProvider client={qc2}>
        <TrophyYardPanel />
      </QueryClientProvider>,
    );
    await waitFor(() => {
      const vals = screen.getAllByTestId('trainer-current-streak').map((el) => el.textContent);
      expect(vals).toContain('0');
    });
  });
});
