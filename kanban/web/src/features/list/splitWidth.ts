/**
 * Split-pane width bounds and localStorage persistence helpers for the 3-pane
 * issues list/detail workspace (KAN-558).
 */

export const LIST_SPLIT_STORAGE_KEY = 'kb.listSplitWidthPx';
export const LIST_SPLIT_MIN_PX = 260;
export const LIST_SPLIT_DEFAULT_PX = 340;
export const DETAIL_PANE_MIN_PX = 420;
export const SPLIT_RESIZER_WIDTH_PX = 8;

export interface SplitWidthBounds {
  minPx: number;
  maxPx: number;
}

/**
 * Compute valid [minPx, maxPx] bounds for the left master rail so the detail
 * pane preserves at least DETAIL_PANE_MIN_PX (420px) + SPLIT_RESIZER_WIDTH_PX (8px)
 * and the list pane never exceeds 65% of the viewport width.
 * Guarantees minPx <= maxPx even on narrow tablet viewports.
 */
export function computeSplitWidthBounds(
  containerWidthPx: number,
  viewportWidthPx: number,
): SplitWidthBounds {
  const safeViewport =
    Number.isFinite(viewportWidthPx) && viewportWidthPx > 0 ? viewportWidthPx : 1440;
  const safeContainer = Number.isFinite(containerWidthPx) ? containerWidthPx : safeViewport;
  const viewportCap = Math.floor(safeViewport * 0.65);
  const detailSafeCap = Math.floor(
    safeContainer - (DETAIL_PANE_MIN_PX + SPLIT_RESIZER_WIDTH_PX),
  );
  const maxPx = Math.max(LIST_SPLIT_MIN_PX, Math.min(viewportCap, detailSafeCap));
  return {
    minPx: LIST_SPLIT_MIN_PX,
    maxPx,
  };
}

/**
 * Clamp a candidate width in pixels to the inclusive [minPx, maxPx] range.
 */
export function clampSplitWidth(widthPx: number, bounds: SplitWidthBounds): number {
  const minPx = Math.min(bounds.minPx, bounds.maxPx);
  const maxPx = Math.max(bounds.minPx, bounds.maxPx);
  const candidate = Number.isFinite(widthPx) ? widthPx : LIST_SPLIT_DEFAULT_PX;
  return Math.round(Math.min(maxPx, Math.max(minPx, candidate)));
}

function getSafeStorage(): Storage | undefined {
  if (typeof window !== 'undefined' && typeof window.localStorage !== 'undefined') {
    return window.localStorage;
  }
  if (typeof localStorage !== 'undefined') {
    return localStorage;
  }
  return undefined;
}

/**
 * Read persisted split width from localStorage, falling back to LIST_SPLIT_DEFAULT_PX
 * on missing, corrupt, negative, zero, or non-finite values.
 */
export function readStoredSplitWidth(): number {
  try {
    const storage = getSafeStorage();
    if (!storage) {
      return LIST_SPLIT_DEFAULT_PX;
    }
    const raw = storage.getItem(LIST_SPLIT_STORAGE_KEY);
    if (raw === null) {
      return LIST_SPLIT_DEFAULT_PX;
    }
    const trimmed = raw.trim();
    if (trimmed.length === 0) {
      return LIST_SPLIT_DEFAULT_PX;
    }
    const parsed = Number(trimmed);
    if (!Number.isFinite(parsed) || parsed <= 0) {
      return LIST_SPLIT_DEFAULT_PX;
    }
    return Math.round(parsed);
  } catch {
    return LIST_SPLIT_DEFAULT_PX;
  }
}

/**
 * Persist the user's preferred split width in pixels to localStorage.
 * Ignores non-finite or non-positive values and storage errors.
 */
export function writeStoredSplitWidth(px: number): void {
  if (!Number.isFinite(px) || px <= 0) {
    return;
  }
  try {
    const storage = getSafeStorage();
    storage?.setItem(LIST_SPLIT_STORAGE_KEY, String(Math.round(px)));
  } catch {
    // Ignore storage quota or private-browsing errors
  }
}
