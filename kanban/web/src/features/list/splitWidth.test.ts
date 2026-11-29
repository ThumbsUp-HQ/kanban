import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import {
  LIST_SPLIT_STORAGE_KEY,
  LIST_SPLIT_MIN_PX,
  LIST_SPLIT_DEFAULT_PX,
  DETAIL_PANE_MIN_PX,
  SPLIT_RESIZER_WIDTH_PX,
  computeSplitWidthBounds,
  clampSplitWidth,
  readStoredSplitWidth,
  writeStoredSplitWidth,
} from './splitWidth';

describe('splitWidth helpers (KAN-558)', () => {
  beforeEach(() => {
    localStorage.clear();
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('exports expected sizing constants', () => {
    expect(LIST_SPLIT_STORAGE_KEY).toBe('kb.listSplitWidthPx');
    expect(LIST_SPLIT_MIN_PX).toBe(260);
    expect(LIST_SPLIT_DEFAULT_PX).toBe(340);
    expect(DETAIL_PANE_MIN_PX).toBe(420);
    expect(SPLIT_RESIZER_WIDTH_PX).toBe(8);
  });

  it('computes desktop and narrow-tablet bounds without inverting minPx > maxPx', () => {
    expect(computeSplitWidthBounds(1440, 1440)).toEqual({
      minPx: 260,
      maxPx: 936,
    });
    expect(computeSplitWidthBounds(768, 1024)).toEqual({
      minPx: 260,
      maxPx: 340,
    });
    expect(computeSplitWidthBounds(712, 1024)).toEqual({
      minPx: 260,
      maxPx: 284,
    });
    expect(computeSplitWidthBounds(500, 1024)).toEqual({
      minPx: 260,
      maxPx: 260,
    });
    expect(computeSplitWidthBounds(Number.NaN, Number.NaN)).toEqual({
      minPx: 260,
      maxPx: 936,
    });
  });

  it('clamps widths cleanly including non-finite and inverted bounds', () => {
    expect(clampSplitWidth(100, { minPx: 260, maxPx: 936 })).toBe(260);
    expect(clampSplitWidth(1200, { minPx: 260, maxPx: 936 })).toBe(936);
    expect(clampSplitWidth(542.6, { minPx: 260, maxPx: 936 })).toBe(543);
    expect(clampSplitWidth(Number.NaN, { minPx: 260, maxPx: 936 })).toBe(340);
    expect(clampSplitWidth(400, { minPx: 300, maxPx: 260 })).toBe(300);
  });

  it('reads valid stored widths and falls back to 340 on corrupt/negative/non-finite inputs', () => {
    expect(readStoredSplitWidth()).toBe(340);

    localStorage.setItem(LIST_SPLIT_STORAGE_KEY, '620');
    expect(readStoredSplitWidth()).toBe(620);

    localStorage.setItem(LIST_SPLIT_STORAGE_KEY, '  512.4  ');
    expect(readStoredSplitWidth()).toBe(512);

    for (const invalid of ['', '   ', 'abc', 'NaN', 'Infinity', '-100', '0', '340px']) {
      localStorage.setItem(LIST_SPLIT_STORAGE_KEY, invalid);
      expect(readStoredSplitWidth()).toBe(340);
    }
  });

  it('writes valid widths and ignores non-positive/non-finite widths or storage exceptions', () => {
    writeStoredSplitWidth(580.4);
    expect(localStorage.getItem(LIST_SPLIT_STORAGE_KEY)).toBe('580');

    writeStoredSplitWidth(Number.NaN);
    writeStoredSplitWidth(0);
    writeStoredSplitWidth(-50);
    expect(localStorage.getItem(LIST_SPLIT_STORAGE_KEY)).toBe('580');

    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('blocked');
    });
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('quota exceeded');
    });

    expect(readStoredSplitWidth()).toBe(340);
    expect(() => {
      writeStoredSplitWidth(450);
    }).not.toThrow();
  });

  it('handles environments where window or localStorage is unavailable', () => {
    const origLocalStorage = Object.getOwnPropertyDescriptor(window, 'localStorage');
    try {
      Object.defineProperty(window, 'localStorage', {
        configurable: true,
        get: () => undefined,
      });
      // When window.localStorage is undefined, fallback should still be safe
      expect(typeof readStoredSplitWidth()).toBe('number');
      expect(() => {
        writeStoredSplitWidth(420);
      }).not.toThrow();
    } finally {
      if (origLocalStorage) {
        Object.defineProperty(window, 'localStorage', origLocalStorage);
      }
    }
  });
});
