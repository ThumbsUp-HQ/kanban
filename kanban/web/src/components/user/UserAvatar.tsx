/**
 * UserAvatar Component (KAN-594).
 * Shared user avatar primitive rendering deterministic 1-2 letter monograms
 * across all UI surfaces with safe allowlisted image loading and zero
 * broken-image flash. Zero inline styles (strict CSP compliance).
 */

import React, { useEffect, useState, type JSX } from 'react';
import './UserAvatar.css';

export type UserAvatarSize = 'xs' | 'sm' | 'md' | 'lg' | 'xl' | '2xl';

export interface UserMonogramInput {
  displayName?: string | null | undefined;
  handle?: string | null | undefined;
  username?: string | null | undefined;
  email?: string | null | undefined;
  redacted?: boolean | undefined;
}

export interface UserAvatarProps extends UserMonogramInput {
  avatarUrl?: string | null | undefined;
  principalId?: string | null | undefined;
  size?: UserAvatarSize | undefined;
  decorative?: boolean | undefined;
  ariaLabel?: string | undefined;
  className?: string | undefined;
  testId?: string | undefined;
  imgTestId?: string | undefined;
  fallbackTestId?: string | undefined;
  broken?: boolean | undefined;
  onValidImageChange?: ((valid: boolean) => void) | undefined;
  onImageError?: ((failedUrl: string) => void) | undefined;
}

const ASCII_CONTROL_REGEX = new RegExp('[\\u0000-\\u001F\\u007F]');
const UUID_LIKE_REGEX =
  /^(?:[a-z]+_)?[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/**
 * Validates that a user avatar URL is strictly a same-origin relative path or
 * an in-session blob: URL. Rejects http:, https:, data:, javascript:, vbscript:,
 * protocol-relative //, backslash-prefixed /\, whitespace-padded, or control-char URLs.
 */
export function isSafeUserAvatarUrl(url: string | null | undefined): url is string {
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

export function isUuidLike(value: string): boolean {
  return UUID_LIKE_REGEX.test(value.trim());
}

function extractMonogramFromCandidate(candidate: string): string | null {
  const rawTokens = candidate.split(/[\s._-]+/);
  const tokens = rawTokens
    .map((t) => t.replace(/[^a-zA-Z0-9]/g, ''))
    .filter((t) => t.length > 0);

  if (tokens.length === 0) {
    return null;
  }

  if (tokens.length >= 2) {
    const first = tokens[0] ?? '';
    const last = tokens[tokens.length - 1] ?? '';
    return (first.charAt(0) + last.charAt(0)).toUpperCase();
  }

  const single = tokens[0] ?? '';
  const camelMatch = /[a-z]([A-Z])/.exec(single);
  if (camelMatch?.[1]) {
    return (single.charAt(0) + camelMatch[1]).toUpperCase();
  }
  return single.charAt(0).toUpperCase();
}

/**
 * Derives a deterministic 1-2 uppercase letter monogram for a user principal.
 * Priority: displayName -> handle (strip @) -> username (strip @) -> email local-part -> 'U'.
 * Redacted principals always render '?'. UUID-like identifiers are skipped.
 */
export function deriveUserMonogram({
  displayName,
  handle,
  username,
  email,
  redacted,
}: UserMonogramInput): string {
  if (redacted === true) {
    return '?';
  }

  const candidates: string[] = [];
  if (typeof displayName === 'string' && displayName.trim().length > 0) {
    candidates.push(displayName.trim());
  }
  if (typeof handle === 'string' && handle.trim().length > 0) {
    const stripped = handle.trim().replace(/^@+/, '');
    if (stripped.length > 0) {
      candidates.push(stripped);
    }
  }
  if (typeof username === 'string' && username.trim().length > 0) {
    const stripped = username.trim().replace(/^@+/, '');
    if (stripped.length > 0) {
      candidates.push(stripped);
    }
  }
  if (typeof email === 'string' && email.trim().length > 0) {
    const trimmedEmail = email.trim();
    const atIndex = trimmedEmail.indexOf('@');
    const localPart = atIndex >= 0 ? trimmedEmail.slice(0, atIndex).trim() : trimmedEmail;
    if (localPart.length > 0) {
      candidates.push(localPart);
    }
  }

  for (const candidate of candidates) {
    if (isUuidLike(candidate)) {
      continue;
    }
    const monogram = extractMonogramFromCandidate(candidate);
    if (monogram) {
      return monogram;
    }
  }

  return 'U';
}

/**
 * Computes a deterministic 1..6 palette tone index from user identity fields.
 */
export function deriveUserTone(input: {
  principalId?: string | null | undefined;
  displayName?: string | null | undefined;
  handle?: string | null | undefined;
  username?: string | null | undefined;
  email?: string | null | undefined;
}): number {
  const seed =
    input.principalId?.trim() ??
    input.displayName?.trim() ??
    input.handle?.trim() ??
    input.username?.trim() ??
    input.email?.trim() ??
    '';
  const clean = seed.toLowerCase();
  if (!clean) {
    return 1;
  }
  let hash = 2166136261;
  for (let i = 0; i < clean.length; i += 1) {
    hash ^= clean.charCodeAt(i);
    hash = Math.imul(hash, 16777619);
  }
  return ((hash >>> 0) % 6) + 1;
}

export function UserAvatar({
  avatarUrl,
  displayName,
  handle,
  username,
  email,
  principalId,
  redacted = false,
  size = 'md',
  decorative = true,
  ariaLabel,
  className,
  testId,
  imgTestId,
  fallbackTestId,
  broken = false,
  onValidImageChange,
  onImageError,
}: UserAvatarProps): JSX.Element {
  const safeUrl = !redacted && !broken && isSafeUserAvatarUrl(avatarUrl) ? avatarUrl : null;
  const [loadedUrl, setLoadedUrl] = useState<string | null>(null);
  const [failedUrl, setFailedUrl] = useState<string | null>(null);

  useEffect(() => {
    if (!safeUrl) {
      onValidImageChange?.(false);
    }
  }, [safeUrl, onValidImageChange]);

  const isImageReady = Boolean(safeUrl && loadedUrl === safeUrl && failedUrl !== safeUrl);

  const monogram = deriveUserMonogram({
    displayName,
    handle,
    username,
    email,
    redacted,
  });

  const toneClass = redacted
    ? 'user-avatar--redacted'
    : `user-avatar--tone-${String(
        deriveUserTone({
          principalId,
          displayName,
          handle,
          username,
          email,
        }),
      )}`;

  const classes = [
    'user-avatar',
    `user-avatar--${size}`,
    toneClass,
    isImageReady ? 'user-avatar--has-image' : '',
    className ?? '',
  ]
    .filter(Boolean)
    .join(' ');

  const resolvedLabel =
    ariaLabel ??
    (redacted ? 'Redacted user' : (displayName?.trim() ?? handle?.trim() ?? username?.trim() ?? 'User'));

  const handleLoad =
    (url: string) =>
    (e: React.SyntheticEvent<HTMLImageElement>): void => {
      const img = e.currentTarget;
      if (img.naturalWidth > 0 && img.naturalHeight > 0) {
        setLoadedUrl(url);
        onValidImageChange?.(true);
      } else {
        setFailedUrl(url);
        setLoadedUrl(null);
        onValidImageChange?.(false);
        onImageError?.(url);
      }
    };

  const handleError = (url: string) => (): void => {
    setFailedUrl(url);
    setLoadedUrl(null);
    onValidImageChange?.(false);
    onImageError?.(url);
  };

  return (
    <span
      className={classes}
      data-testid={testId}
      aria-hidden={decorative ? 'true' : undefined}
      role={decorative ? undefined : 'img'}
      aria-label={decorative ? undefined : resolvedLabel}
    >
      <span className="user-avatar__fallback" data-testid={fallbackTestId} aria-hidden="true">
        {monogram}
      </span>
      {safeUrl && failedUrl !== safeUrl ? (
        <img
          src={safeUrl}
          alt={decorative ? '' : resolvedLabel}
          data-testid={imgTestId}
          draggable={false}
          className={`user-avatar__img ${
            isImageReady ? 'user-avatar__img--ready' : 'user-avatar__img--loading'
          }`}
          onLoad={handleLoad(safeUrl)}
          onError={handleError(safeUrl)}
        />
      ) : null}
    </span>
  );
}
