/**
 * EntityAvatar Component (KAN-566).
 * Shared avatar/badge primitive for Workspaces and Projects supporting
 * deterministic 2-letter monograms, safe single-grapheme emoji, and
 * allowlisted image icons with automatic monogram fallback.
 * Zero inline styles (strict CSP compliance).
 */

import React, { useState, type JSX } from 'react';
import './EntityAvatar.css';

export type EntityIconType = 'letters' | 'emoji' | 'image';
export type EntityAvatarSize = 'xs' | 'sm' | 'md' | 'lg' | 'xl';
export type EntityAvatarShape = 'rounded' | 'square' | 'circle';

export interface EntityAvatarProps {
  iconType?: EntityIconType | null | undefined;
  iconEmoji?: string | null | undefined;
  iconUrl?: string | null | undefined;
  name: string;
  identifier?: string | null | undefined;
  size?: EntityAvatarSize | undefined;
  shape?: EntityAvatarShape | undefined;
  decorative?: boolean | undefined;
  tone?: number | undefined;
  className?: string | undefined;
  testId?: string | undefined;
}

const ASCII_CONTROL_REGEX = new RegExp('[\\u0000-\\u001F\\u007F]');

/**
 * Validates that an image URL is strictly a same-origin relative path or an
 * in-session blob: URL. Rejects http:, https:, data:, javascript:, protocol-
 * relative //, backslash-prefixed /\, whitespace-padded, or control-char URLs.
 */
export function isSafeEntityIconUrl(url: string | null | undefined): boolean {
  if (typeof url !== 'string' || url.length === 0) {
    return false;
  }
  if (url !== url.trim() || ASCII_CONTROL_REGEX.test(url)) {
    return false;
  }
  if (url.startsWith('blob:')) {
    return url.length > 'blob:'.length;
  }
  return url.startsWith('/') && !url.startsWith('//') && !url.startsWith('/\\');
}

/**
 * Derives a deterministic 1-2 character uppercase monogram for a Workspace or Project.
 * - When `identifier` contains >= 1 ASCII alphanumeric character (e.g. "KAN", "OI",
 *   "PIKVMMCP", "X"), returns the first 2 uppercase alphanumeric characters.
 * - Otherwise derives sanitized 2-letter uppercase initials from `name`:
 *   multi-word names use the first alphanumeric char of the first 2 words;
 *   single-word names use the first 2 uppercase alphanumeric chars ("General" -> "GE").
 */
export function deriveEntityLetters(
  name: string | null | undefined,
  identifier?: string | null,
): string {
  if (typeof identifier === 'string' && identifier.trim().length > 0) {
    const cleanedId = identifier.replace(/[^a-zA-Z0-9]/g, '').toUpperCase();
    if (cleanedId.length >= 1) {
      return cleanedId.slice(0, 2);
    }
  }

  if (!name) {
    return 'K';
  }

  const cleaned = name
    .replace(/\[\s*👍\s*\]|[👍]|[\[\]]/gu, '')
    .trim();
  if (!cleaned) {
    return 'K';
  }

  const words = cleaned
    .split(/[\s\-_]+/)
    .map((w) => w.replace(/[^a-zA-Z0-9]/g, ''))
    .filter((w) => w.length > 0);

  const w0 = words[0];
  const w1 = words[1];

  if (w0 && w1) {
    return (w0.charAt(0) + w1.charAt(0)).toUpperCase();
  }

  if (w0) {
    return w0.slice(0, 2).toUpperCase();
  }

  return 'K';
}

/**
 * Computes a deterministic 1..6 palette tone index from identifier or name.
 */
export function deriveEntityTone(
  name: string | null | undefined,
  identifier?: string | null,
  toneOverride?: number,
): number {
  if (
    typeof toneOverride === 'number' &&
    Number.isFinite(toneOverride) &&
    toneOverride >= 1 &&
    toneOverride <= 6
  ) {
    return Math.trunc(toneOverride);
  }

  const seed = (identifier && identifier.trim().length > 0 ? identifier : name) ?? '';
  const clean = seed.trim().toLowerCase();
  if (!clean) {
    return 1;
  }

  let hash = 0;
  for (let i = 0; i < clean.length; i++) {
    hash = (hash * 31 + clean.charCodeAt(i)) >>> 0;
  }
  return (hash % 6) + 1;
}

export function EntityAvatar({
  iconType = 'letters',
  iconEmoji,
  iconUrl,
  name,
  identifier,
  size = 'md',
  shape = 'rounded',
  decorative = true,
  tone,
  className = '',
  testId = 'entity-avatar',
}: EntityAvatarProps): JSX.Element {
  const [failedUrl, setFailedUrl] = useState<string | null>(null);

  const effectiveType: EntityIconType = iconType ?? 'letters';
  const safeIconUrl =
    effectiveType === 'image' && isSafeEntityIconUrl(iconUrl) && typeof iconUrl === 'string'
      ? iconUrl
      : null;
  const showImage = safeIconUrl !== null && failedUrl !== safeIconUrl;

  const trimmedEmoji = typeof iconEmoji === 'string' ? iconEmoji.trim() : '';
  const showEmoji = !showImage && effectiveType === 'emoji' && trimmedEmoji.length > 0;

  const resolvedTone = deriveEntityTone(name, identifier, tone);
  const letters = deriveEntityLetters(name, identifier);

  const mode: EntityIconType = showImage ? 'image' : showEmoji ? 'emoji' : 'letters';

  const rootClassName = [
    'entity-avatar',
    `entity-avatar--${size}`,
    `entity-avatar--${shape}`,
    mode === 'letters' ? `entity-avatar--tone-${String(resolvedTone)}` : 'entity-avatar--media',
    className,
  ]
    .filter(Boolean)
    .join(' ');

  const accessibleProps = decorative
    ? { 'aria-hidden': true as const }
    : showImage
      ? {}
      : { role: 'img' as const, 'aria-label': name };

  return (
    <span
      className={rootClassName}
      data-testid={testId}
      data-tone={resolvedTone}
      data-icon-mode={mode}
      {...accessibleProps}
    >
      {showImage && safeIconUrl ? (
        <img
          className="entity-avatar__image"
          src={safeIconUrl}
          alt={decorative ? '' : name}
          draggable={false}
          onError={() => {
            setFailedUrl(safeIconUrl);
          }}
        />
      ) : showEmoji ? (
        <span className="entity-avatar__emoji">{trimmedEmoji}</span>
      ) : (
        <span className="entity-avatar__letters">{letters}</span>
      )}
    </span>
  );
}
