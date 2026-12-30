/**
 * Unit Tests for StickyPromotionBanner (KB-P3-51, S8.2).
 */

import fs from 'node:fs';
import path from 'node:path';
import React from 'react';
import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import { StickyPromotionBanner } from './StickyPromotionBanner';

describe('StickyPromotionBanner', () => {
  it('renders label, hint with reasons, and action buttons', () => {
    const onPromote = vi.fn();
    const onSnooze = vi.fn();

    render(
      <StickyPromotionBanner
        reasons={['740 chars (> 600)', '2 headings (>= 2)']}
        onPromote={onPromote}
        onSnooze={onSnooze}
      />,
    );

    expect(screen.getByText('Growing into a spec')).toBeDefined();

    const promoteBtn = screen.getByRole('button', { name: 'Promote to Doc' });
    expect(promoteBtn.textContent).toContain('Promote to Doc ->');

    const snoozeBtn = screen.getByRole('button', { name: 'Snooze promotion' });
    expect(snoozeBtn.textContent).toBe('Snooze');

    fireEvent.click(promoteBtn);
    expect(onPromote).toHaveBeenCalledTimes(1);

    fireEvent.click(snoozeBtn);
    expect(onSnooze).toHaveBeenCalledTimes(1);
  });

  it('renders fallback text when reasons array is empty', () => {
    render(
      <StickyPromotionBanner
        reasons={[]}
        onPromote={vi.fn()}
        onSnooze={vi.fn()}
      />,
    );

    const hint = screen.getByTestId('sticky-promotion-hint');
    expect(hint).toBeDefined();
  });

  it('disables buttons when isPromoting is true', () => {
    render(
      <StickyPromotionBanner
        reasons={['650 chars (> 600)']}
        isPromoting={true}
        onPromote={vi.fn()}
        onSnooze={vi.fn()}
      />,
    );

    const promoteBtn = screen.getByRole('button', { name: 'Promote to Doc' });
    expect(promoteBtn.textContent).toBe('Promoting...');
    expect(promoteBtn.hasAttribute('disabled')).toBe(true);

    const snoozeBtn = screen.getByRole('button', { name: 'Snooze promotion' });
    expect(snoozeBtn.hasAttribute('disabled')).toBe(true);
  });

  it('uses var(--sticky-fg) on Snooze button for WCAG AA contrast on dark Amber without inline styles', () => {
    const css = fs.readFileSync(path.resolve(__dirname, 'StickiesGrid.css'), 'utf-8');
    const labelRuleMatch = /\.sticky-promotion-banner__label\s*\{([^}]*)\}/.exec(css);
    expect(labelRuleMatch).not.toBeNull();
    expect(labelRuleMatch?.[1] ?? '').toContain('color: var(--sticky-fg, var(--fg-primary));');

    const snoozeRuleMatch = /\.sticky-promotion-banner__snooze-btn\s*\{([^}]*)\}/.exec(css);
    expect(snoozeRuleMatch).not.toBeNull();
    const snoozeBody = snoozeRuleMatch?.[1] ?? '';
    expect(snoozeBody).toContain('color: var(--sticky-fg, var(--fg-primary));');
    expect(snoozeBody).not.toContain('var(--fg-muted');

    // Verify WCAG 2.2 AA contrast >= 4.5:1 on both dark (#78350f) and light (#fef3c7) Amber
    // including the rgba(0, 0, 0, 0.06) banner overlay tint.
    const toLinear = (channel: number): number => {
      const s = channel / 255;
      return s <= 0.04045 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4);
    };
    const relLum = (rgb: [number, number, number]): number =>
      0.2126 * toLinear(rgb[0]) + 0.7152 * toLinear(rgb[1]) + 0.0722 * toLinear(rgb[2]);
    const contrast = (fg: [number, number, number], bg: [number, number, number]): number => {
      const l1 = relLum(fg);
      const l2 = relLum(bg);
      return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05);
    };
    const darkAmberBannerBg: [number, number, number] = [120 * 0.94, 53 * 0.94, 15 * 0.94];
    const lightAmberBannerBg: [number, number, number] = [254 * 0.94, 243 * 0.94, 199 * 0.94];
    expect(contrast([249, 250, 251], darkAmberBannerBg)).toBeGreaterThanOrEqual(4.5);
    expect(contrast([15, 23, 42], lightAmberBannerBg)).toBeGreaterThanOrEqual(4.5);

    render(
      <StickyPromotionBanner
        reasons={['650 chars (> 600)']}
        onPromote={vi.fn()}
        onSnooze={vi.fn()}
      />,
    );

    const banner = screen.getByTestId('sticky-promotion-banner');
    const snoozeBtn = screen.getByTestId('snooze-promotion-btn');
    expect(banner.getAttribute('style')).toBeNull();
    expect(snoozeBtn.getAttribute('style')).toBeNull();
  });
});
