import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { act, render, screen } from '@testing-library/react';
import React from 'react';
import fs from 'node:fs';
import path from 'node:path';
import {
  MeatloafCardFrame,
  type MeatloafCardSize,
  type MeatloafRarity,
} from '../MeatloafCardFrame';

const CSS_PATH = path.resolve(import.meta.dirname, '../MeatloafCardFrame.css');

describe('MeatloafCardFrame (KAN-591)', () => {
  let originalMatchMedia: ((query: string) => MediaQueryList) | undefined;

  beforeEach(() => {
    originalMatchMedia =
      typeof window.matchMedia === 'function' ? window.matchMedia.bind(window) : undefined;
  });

  afterEach(() => {
    if (originalMatchMedia) {
      window.matchMedia = originalMatchMedia;
    } else {
      Reflect.deleteProperty(window, 'matchMedia');
    }
    vi.restoreAllMocks();
  });

  it('renders all 5 rarity variants with chamfered brackets, reticle ticks, and zero inline styles', () => {
    const rarities: MeatloafRarity[] = ['common', 'silver', 'gold', 'epic', 'legendary'];

    for (const rarity of rarities) {
      const { container, unmount } = render(
        <MeatloafCardFrame
          rarity={rarity}
          caption={`Meatloaf ${rarity}`}
          src="/assets/meatloaf/01-first-kanban-thrill.webp"
          alt={`Meatloaf ${rarity} card`}
        />,
      );

      const figure = container.querySelector('figure');
      expect(figure).not.toBeNull();
      expect(figure?.classList.contains('meatloaf-card')).toBe(true);
      expect(figure?.classList.contains(`meatloaf-card--${rarity}`)).toBe(true);
      expect(figure?.classList.contains('meatloaf-card--md')).toBe(true);
      expect(figure?.getAttribute('data-rarity')).toBe(rarity);
      expect(figure?.getAttribute('data-secret-locked')).toBe('false');

      // Four symmetrical L-shaped corner rail brackets and four outer reticle ticks
      expect(container.querySelectorAll('.meatloaf-card__bracket')).toHaveLength(4);
      expect(container.querySelectorAll('.meatloaf-card__reticle')).toHaveLength(4);

      // Zero inline style attributes anywhere in the rendered subtree (style-src 'self' CSP)
      expect(container.querySelectorAll('[style]')).toHaveLength(0);

      // Legendary renders foil sheen overlay; non-legendary does not
      const foil = container.querySelector('.meatloaf-card__foil');
      if (rarity === 'legendary') {
        expect(foil).not.toBeNull();
      } else {
        expect(foil).toBeNull();
      }

      // Uppercase stadium-pill nameplate
      const nameplate = container.querySelector('figcaption.meatloaf-card__nameplate');
      expect(nameplate?.textContent).toBe(`Meatloaf ${rarity}`);

      const img = screen.getByRole('img', { name: `Meatloaf ${rarity} card` });
      expect(img.getAttribute('src')).toBe('/assets/meatloaf/01-first-kanban-thrill.webp');

      unmount();
    }
  });

  it('renders all size variants and optional custom className with zero inline styles', () => {
    const sizes: MeatloafCardSize[] = ['sm', 'md', 'lg'];
    for (const size of sizes) {
      const { container, unmount } = render(
        <MeatloafCardFrame
          rarity="gold"
          size={size}
          className="custom-trophy-slot"
          caption="Century Club"
          src="/assets/meatloaf/10-century-club-closer.webp"
          alt="Century Club"
        />,
      );
      const figure = container.querySelector('figure');
      expect(figure?.classList.contains(`meatloaf-card--${size}`)).toBe(true);
      expect(figure?.classList.contains('custom-trophy-slot')).toBe(true);
      expect(figure?.getAttribute('data-size')).toBe(size);
      expect(container.querySelectorAll('[style]')).toHaveLength(0);
      unmount();
    }
  });

  it('renders secretLocked silhouette state and suppresses legendary foil sheen', () => {
    const { container } = render(
      <MeatloafCardFrame
        rarity="legendary"
        caption="???"
        src="/assets/meatloaf/27-midnight-zoomies-shipper.webp"
        alt="Locked Secret Achievement"
        secretLocked
      />,
    );

    const figure = container.querySelector('figure');
    expect(figure?.classList.contains('meatloaf-card--secret-locked')).toBe(true);
    expect(figure?.getAttribute('data-secret-locked')).toBe('true');
    expect(container.querySelector('.meatloaf-card__secret-overlay')).not.toBeNull();
    expect(container.querySelector('.meatloaf-card__secret-glyph')?.textContent).toBe('?');
    expect(container.querySelector('.meatloaf-card__foil')).toBeNull();
    expect(container.querySelectorAll('[style]')).toHaveLength(0);
  });

  it('adds meatloaf-card--reduced-motion class and responds to media query changes', () => {
    let changeListener: ((event: MediaQueryListEvent) => void) | null = null;
    window.matchMedia = vi.fn().mockImplementation((query: string) => ({
      matches: query.includes('prefers-reduced-motion: reduce'),
      media: query,
      onchange: null,
      addListener: vi.fn(),
      removeListener: vi.fn(),
      addEventListener: (_event: string, listener: (e: MediaQueryListEvent) => void) => {
        changeListener = listener;
      },
      removeEventListener: vi.fn(),
      dispatchEvent: vi.fn(),
    }));

    const { container } = render(
      <MeatloafCardFrame
        rarity="legendary"
        caption="Grand Master"
        src="/assets/meatloaf/08-agility-champion-flow.webp"
        alt="Grand Master"
      />,
    );

    const figure = container.querySelector('figure');
    expect(figure?.classList.contains('meatloaf-card--reduced-motion')).toBe(true);

    act(() => {
      changeListener?.({ matches: false } as MediaQueryListEvent);
    });
    expect(figure?.classList.contains('meatloaf-card--reduced-motion')).toBe(false);
  });

  it('handles missing window.matchMedia and legacy MediaQueryList without addEventListener', () => {
    Reflect.deleteProperty(window, 'matchMedia');
    const { container, unmount } = render(
      <MeatloafCardFrame
        rarity="common"
        caption="Fallback"
        src="/assets/meatloaf/01-first-kanban-thrill.webp"
        alt="Fallback"
      />,
    );
    expect(container.querySelector('figure')?.classList.contains('meatloaf-card--reduced-motion')).toBe(
      false,
    );
    unmount();

    window.matchMedia = vi.fn().mockImplementation((query: string) => ({
      matches: false,
      media: query,
      onchange: null,
    }));
    const { container: legacyContainer } = render(
      <MeatloafCardFrame
        rarity="epic"
        caption="Legacy MQL"
        src="/assets/meatloaf/16-ironclad-vault-bone.webp"
        alt="Legacy MQL"
      />,
    );
    expect(
      legacyContainer.querySelector('figure')?.classList.contains('meatloaf-card--reduced-motion'),
    ).toBe(false);
  });

  it('enforces chamfer clip-path, colored tier borders, uppercase nameplate, 5 rarity hex tokens, and reduced-motion CSS', () => {
    const css = fs.readFileSync(CSS_PATH, 'utf8');
    expect(css).toContain('clip-path: polygon(');
    expect(css).toContain('text-transform: uppercase;');
    expect(css).toContain('border-radius: 9999px;');
    expect(css).toContain('border: 2.5px solid #E09F3E;');
    expect(css).toContain('#E09F3E');
    expect(css).toContain('#B8C4CC');
    expect(css).toContain('#F2B705');
    expect(css).toContain('#2EAE6D');
    expect(css).toContain('#8A4FFF');
    expect(css).toContain('@media (prefers-reduced-motion: reduce)');
    expect(css).toContain('.meatloaf-card--reduced-motion');
    expect(css).toContain('.meatloaf-card:hover .meatloaf-card__tooltip');
    expect(css).toContain('animation: none !important;');
  });

  it('renders accessible hover tooltip and title fallback with current and previous tier accomplishments', () => {
    const { container, rerender } = render(
      <MeatloafCardFrame
        rarity="gold"
        caption="Context Hound"
        src="/assets/meatloaf/02-sniff-test-reader.webp"
        alt="Context Hound"
        hoverDetails={{
          currentEarnedText: 'Read 100 docs or issues to the end',
          previousEarnedText: 'Tier 1: Read 1 doc; Tier 2: Read 50 docs',
        }}
      />,
    );

    const figure = container.querySelector('figure');
    expect(figure?.classList.contains('meatloaf-card--has-tooltip')).toBe(true);
    expect(figure?.getAttribute('tabindex')).toBe('0');
    expect(figure?.getAttribute('title')).toBe(
      'Current Tier: Read 100 docs or issues to the end | Previous Tier: Tier 1: Read 1 doc; Tier 2: Read 50 docs',
    );

    const tooltip = screen.getByTestId('meatloaf-hover-tooltip');
    expect(tooltip.getAttribute('role')).toBe('tooltip');
    expect(figure?.getAttribute('aria-describedby')).toBe(tooltip.getAttribute('id'));
    expect(tooltip.textContent).toContain('Current Tier:');
    expect(tooltip.textContent).toContain('Read 100 docs or issues to the end');
    expect(tooltip.textContent).toContain('Previous Tier:');
    expect(tooltip.textContent).toContain('Tier 1: Read 1 doc; Tier 2: Read 50 docs');
    expect(container.querySelectorAll('[style]')).toHaveLength(0);

    // Rerender without previousEarnedText
    rerender(
      <MeatloafCardFrame
        rarity="common"
        caption="Sniff Test"
        src="/assets/meatloaf/02-sniff-test-reader.webp"
        alt="Sniff Test"
        hoverDetails={{
          currentEarnedText: 'Read 1 doc or issue to the end',
          previousEarnedText: null,
        }}
      />,
    );

    expect(figure?.getAttribute('title')).toBe('Current Tier: Read 1 doc or issue to the end');
    const updatedTooltip = screen.getByTestId('meatloaf-hover-tooltip');
    expect(updatedTooltip.textContent).toContain('Read 1 doc or issue to the end');
    expect(updatedTooltip.textContent).not.toContain('Previous Tier:');
  });
});
