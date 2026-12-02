import React, { useEffect, useState, type JSX } from 'react';
import './MeatloafCardFrame.css';

export type MeatloafRarity = 'common' | 'silver' | 'gold' | 'epic' | 'legendary';
export type MeatloafCardSize = 'sm' | 'md' | 'lg';

export interface MeatloafCardFrameProps {
  rarity: MeatloafRarity;
  caption: string;
  src: string;
  alt: string;
  secretLocked?: boolean;
  size?: MeatloafCardSize;
  className?: string;
}

const REDUCED_MOTION_QUERY = '(prefers-reduced-motion: reduce)';

function readReducedMotionPreference(): boolean {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') {
    return false;
  }
  return window.matchMedia(REDUCED_MOTION_QUERY).matches;
}

/**
 * Chamfered Tech-Bracket collectible frame for Meatloaf achievement cards.
 * Uses pure static CSS classes and CSS custom properties with zero inline styles.
 */
export function MeatloafCardFrame({
  rarity,
  caption,
  src,
  alt,
  secretLocked = false,
  size = 'md',
  className,
}: MeatloafCardFrameProps): JSX.Element {
  const [prefersReducedMotion, setPrefersReducedMotion] = useState<boolean>(
    readReducedMotionPreference,
  );

  useEffect(() => {
    if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') {
      return undefined;
    }
    const mediaQuery = window.matchMedia(REDUCED_MOTION_QUERY);

    const handleChange = (event: MediaQueryListEvent): void => {
      setPrefersReducedMotion(event.matches);
    };

    if (typeof mediaQuery.addEventListener === 'function') {
      mediaQuery.addEventListener('change', handleChange);
      return () => {
        mediaQuery.removeEventListener('change', handleChange);
      };
    }
    return undefined;
  }, []);

  const classes = [
    'meatloaf-card',
    `meatloaf-card--${rarity}`,
    `meatloaf-card--${size}`,
    secretLocked ? 'meatloaf-card--secret-locked' : '',
    prefersReducedMotion ? 'meatloaf-card--reduced-motion' : '',
    className ?? '',
  ]
    .filter(Boolean)
    .join(' ');

  return (
    <figure
      className={classes}
      data-rarity={rarity}
      data-size={size}
      data-secret-locked={secretLocked ? 'true' : 'false'}
    >
      <div className="meatloaf-card__frame">
        <span
          className="meatloaf-card__reticle meatloaf-card__reticle--top"
          aria-hidden="true"
        />
        <span
          className="meatloaf-card__reticle meatloaf-card__reticle--right"
          aria-hidden="true"
        />
        <span
          className="meatloaf-card__reticle meatloaf-card__reticle--bottom"
          aria-hidden="true"
        />
        <span
          className="meatloaf-card__reticle meatloaf-card__reticle--left"
          aria-hidden="true"
        />

        <span
          className="meatloaf-card__bracket meatloaf-card__bracket--tl"
          aria-hidden="true"
        />
        <span
          className="meatloaf-card__bracket meatloaf-card__bracket--tr"
          aria-hidden="true"
        />
        <span
          className="meatloaf-card__bracket meatloaf-card__bracket--bl"
          aria-hidden="true"
        />
        <span
          className="meatloaf-card__bracket meatloaf-card__bracket--br"
          aria-hidden="true"
        />

        <div className="meatloaf-card__viewport-bezel">
          <div className="meatloaf-card__viewport">
            <img
              className="meatloaf-card__image"
              src={src}
              alt={alt}
              loading="lazy"
              decoding="async"
            />
            {rarity === 'legendary' && !secretLocked && (
              <span className="meatloaf-card__foil" aria-hidden="true" />
            )}
            {secretLocked && (
              <span className="meatloaf-card__secret-overlay" aria-hidden="true">
                <span className="meatloaf-card__secret-glyph">?</span>
              </span>
            )}
          </div>
        </div>
      </div>

      <figcaption className="meatloaf-card__nameplate">{caption}</figcaption>
    </figure>
  );
}
