// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import type { JSX } from 'react';
import './BrandMark.css';

export type BrandMarkSize = 'sm' | 'md' | 'lg';

const BRAND_MARK_PX: Record<BrandMarkSize, number> = {
  sm: 20,
  md: 24,
  lg: 28,
};

export interface BrandMarkProps {
  /** Visual icon scale preset. Defaults to `'md'` (24x24px icon). */
  size?: BrandMarkSize;
  /** Whether to display the lowercase `kanban` wordmark beside the SVG mark. Defaults to `true`. */
  showWordmark?: boolean;
  /** Optional extra CSS class name(s) appended to the root container. */
  className?: string;
  /** Optional `data-testid` override. Defaults to `'brand-mark'`. */
  testId?: string;
}

/**
 * Shared crisp inline SVG thumbs-up brand mark paired with the lowercase `kanban` wordmark.
 * Zero inline styles (CSP `style-src 'self'`) and zero reliance on OS emoji webfonts.
 */
export function BrandMark({
  size = 'md',
  showWordmark = true,
  className,
  testId = 'brand-mark',
}: BrandMarkProps): JSX.Element {
  const iconPx = BRAND_MARK_PX[size];
  const rootClassName = className
    ? `kb-brand-mark kb-brand-mark--${size} ${className}`
    : `kb-brand-mark kb-brand-mark--${size}`;

  return (
    <span className={rootClassName} data-testid={testId}>
      <svg
        className="kb-brand-mark__icon"
        width={iconPx}
        height={iconPx}
        viewBox="0 0 28 28"
        fill="none"
        xmlns="http://www.w3.org/2000/svg"
        aria-hidden="true"
        focusable="false"
      >
        <rect className="kb-brand-mark__bg" width="28" height="28" rx="7" />
        <path
          className="kb-brand-mark__glyph"
          d="M9.25 13.5V20.5H7.25C6.69772 20.5 6.25 20.0523 6.25 19.5V14.5C6.25 13.9477 6.69772 13.5 7.25 13.5H9.25ZM11.25 13.1V20.5H18.12C19.04 20.5 19.83 19.88 20.05 18.99L21.37 13.79C21.65 12.69 20.82 11.62 19.68 11.62H16.25L16.77 8.85C16.95 7.91 16.38 6.99 15.46 6.72C15.01 6.59 14.52 6.79 14.28 7.19L11.25 13.1Z"
          fill="currentColor"
        />
      </svg>
      {showWordmark ? (
        <span className="kb-brand-mark__wordmark">kanban</span>
      ) : null}
    </span>
  );
}
