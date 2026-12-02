import React, { useEffect, useId, useState, type JSX } from 'react';
import './MeatloafCardFrame.css';

export type MeatloafRarity = 'common' | 'silver' | 'gold' | 'epic' | 'legendary';
export type MeatloafCardSize = 'sm' | 'md' | 'lg';

export interface MeatloafHoverDetails {
  currentEarnedText: string;
  previousEarnedText?: string | null;
}

export interface MeatloafCardFrameProps {
  rarity: MeatloafRarity;
  caption: string;
  src: string;
  alt: string;
  secretLocked?: boolean;
  size?: MeatloafCardSize;
  className?: string;
  hoverDetails?: MeatloafHoverDetails;
}

const REDUCED_MOTION_QUERY = '(prefers-reduced-motion: reduce)';

function readReducedMotionPreference(): boolean {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') {
    return false;
  }
  return window.matchMedia(REDUCED_MOTION_QUERY).matches;
}

function buildNativeTitle(hoverDetails?: MeatloafHoverDetails): string | undefined {
  if (!hoverDetails) {
    return undefined;
  }
  if (hoverDetails.previousEarnedText) {
    return `Current Tier: ${hoverDetails.currentEarnedText} | Previous Tier: ${hoverDetails.previousEarnedText}`;
  }
  return `Current Tier: ${hoverDetails.currentEarnedText}`;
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
  hoverDetails,
}: MeatloafCardFrameProps): JSX.Element {
  const tooltipId = useId();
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
    hoverDetails ? 'meatloaf-card--has-tooltip' : '',
    className ?? '',
  ]
    .filter(Boolean)
    .join(' ');

  const nativeTitle = buildNativeTitle(hoverDetails);

  return (
    <figure
      className={classes}
      data-rarity={rarity}
      data-size={size}
      data-secret-locked={secretLocked ? 'true' : 'false'}
      title={nativeTitle}
      tabIndex={hoverDetails ? 0 : undefined}
      aria-describedby={hoverDetails ? tooltipId : undefined}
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

      {hoverDetails && (
        <div
          id={tooltipId}
          role="tooltip"
          className="meatloaf-card__tooltip"
          data-testid="meatloaf-hover-tooltip"
        >
          <div className="meatloaf-card__tooltip-row">
            <span className="meatloaf-card__tooltip-label">Current Tier:</span>{' '}
            <span className="meatloaf-card__tooltip-text">
              {hoverDetails.currentEarnedText}
            </span>
          </div>
          {hoverDetails.previousEarnedText && (
            <div className="meatloaf-card__tooltip-row meatloaf-card__tooltip-row--previous">
              <span className="meatloaf-card__tooltip-label">Previous Tier:</span>{' '}
              <span className="meatloaf-card__tooltip-text">
                {hoverDetails.previousEarnedText}
              </span>
            </div>
          )}
        </div>
      )}
    </figure>
  );
}
