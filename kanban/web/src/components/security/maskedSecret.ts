// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

/**
 * Shared cross-browser secret masking & password-manager suppression helpers (SEC-WEBUI-003).
 *
 * Ensures write-only secrets rendered inside `type="text"` inputs (to avoid browser password-save
 * prompts on admin API keys, OAuth client secrets, LDAP bind passwords, and Git PATs) never leak
 * cleartext on browsers without `-webkit-text-security` support (e.g. Firefox / Gecko).
 */

export const SECRET_MASK_BULLET = '\u2022';

/**
 * Returns true when the current environment supports CSS `-webkit-text-security: disc`.
 * Falls back to false on Firefox / Gecko so callers substitute bullet characters (`•`).
 */
export function supportsWebkitTextSecurity(): boolean {
  if (typeof CSS !== 'undefined' && typeof CSS.supports === 'function') {
    return CSS.supports('-webkit-text-security', 'disc');
  }
  if (typeof navigator !== 'undefined' && /\bfirefox\b/i.test(navigator.userAgent)) {
    return false;
  }
  return true;
}

/**
 * Reconstructs the real secret value when editing a bullet-masked input in non-WebKit browsers.
 */
export function computeNextMaskedSecret(
  prevSecret: string,
  nextDisplay: string,
  cursorPos?: number | null,
): string {
  if (!nextDisplay) {
    return '';
  }
  if (!prevSecret) {
    return nextDisplay;
  }
  const oldMask = SECRET_MASK_BULLET.repeat(prevSecret.length);
  if (nextDisplay === oldMask) {
    return prevSecret;
  }

  const isAllBullets = Array.from(nextDisplay).every((ch) => ch === SECRET_MASK_BULLET);
  if (isAllBullets && nextDisplay.length < oldMask.length) {
    const deletedCount = oldMask.length - nextDisplay.length;
    if (
      cursorPos !== undefined &&
      cursorPos !== null &&
      cursorPos >= 0 &&
      cursorPos <= prevSecret.length
    ) {
      return prevSecret.slice(0, cursorPos) + prevSecret.slice(cursorPos + deletedCount);
    }
    return prevSecret.slice(0, prevSecret.length - deletedCount);
  }

  let prefixLen = 0;
  while (
    prefixLen < oldMask.length &&
    prefixLen < nextDisplay.length &&
    oldMask[prefixLen] === nextDisplay[prefixLen]
  ) {
    prefixLen++;
  }

  let suffixLen = 0;
  while (
    suffixLen < oldMask.length - prefixLen &&
    suffixLen < nextDisplay.length - prefixLen &&
    oldMask[oldMask.length - 1 - suffixLen] === nextDisplay[nextDisplay.length - 1 - suffixLen]
  ) {
    suffixLen++;
  }

  const inserted = nextDisplay.slice(prefixLen, nextDisplay.length - suffixLen);
  const delEnd = prevSecret.length - suffixLen;
  return prevSecret.slice(0, prefixLen) + inserted + prevSecret.slice(delEnd);
}

/**
 * Returns the DOM input value to render for a masked secret field.
 */
export function getMaskedSecretDisplayValue(
  secret: string,
  isRevealed = false,
  webkitSupported: boolean = supportsWebkitTextSecurity(),
): string {
  if (!webkitSupported && !isRevealed) {
    return SECRET_MASK_BULLET.repeat(secret.length);
  }
  return secret;
}

/**
 * Resolves the next underlying secret value from an input change event.
 */
export function resolveNextSecretValue(
  prevSecret: string,
  nextDisplay: string,
  cursorPos?: number | null,
  isRevealed = false,
  webkitSupported: boolean = supportsWebkitTextSecurity(),
): string {
  if (!webkitSupported && !isRevealed) {
    return computeNextMaskedSecret(prevSecret, nextDisplay, cursorPos);
  }
  return nextDisplay;
}
