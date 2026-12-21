/**
 * Shared WAI-ARIA 1.2 In-Place Combobox Hook (KAN-575).
 * Manages inline edit state, unfiltered initial list, dynamic viewport-fit
 * truncation, safe substring highlight slicing, and keyboard navigation.
 */

import {
  useCallback,
  useEffect,
  useId,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent,
  type RefObject,
} from 'react';
import type { EntityIconType } from './EntityAvatar';

export interface InPlaceComboboxItem {
  id: string;
  name: string;
  secondaryKey: string;
  avatarIdentifier?: string | null | undefined;
  isCurrent?: boolean | undefined;
  iconType?: EntityIconType | null | undefined;
  iconEmoji?: string | null | undefined;
  iconUrl?: string | null | undefined;
}

export interface InPlaceComboboxAction {
  id: string;
  label: string;
  icon?: string | undefined;
  testId?: string | undefined;
  kind?: 'default' | 'create' | undefined;
  onSelect: () => void;
}

export interface HighlightedSegment {
  readonly text: string;
  readonly isMatch: boolean;
}

/**
 * Safely splits text into matched and unmatched segments without regex or innerHTML.
 */
export function splitHighlightedMatch(
  text: string,
  query: string,
  isFilterDirty: boolean,
): readonly HighlightedSegment[] {
  if (!isFilterDirty) {
    return [{ text, isMatch: false }];
  }
  const trimmed = query.trim();
  if (!trimmed) {
    return [{ text, isMatch: false }];
  }
  const lowerText = text.toLowerCase();
  const lowerQuery = trimmed.toLowerCase();
  if (lowerText.length !== text.length || lowerQuery.length !== trimmed.length) {
    return [{ text, isMatch: false }];
  }
  const matchIdx = lowerText.indexOf(lowerQuery);
  if (matchIdx === -1) {
    return [{ text, isMatch: false }];
  }
  const segments: HighlightedSegment[] = [];
  if (matchIdx > 0) {
    segments.push({ text: text.slice(0, matchIdx), isMatch: false });
  }
  segments.push({
    text: text.slice(matchIdx, matchIdx + trimmed.length),
    isMatch: true,
  });
  const afterIdx = matchIdx + trimmed.length;
  if (afterIdx < text.length) {
    segments.push({ text: text.slice(afterIdx), isMatch: false });
  }
  return segments;
}

export interface UseInPlaceComboboxOptions<T extends InPlaceComboboxItem> {
  items: readonly T[];
  footerActions: readonly InPlaceComboboxAction[];
  anchorRef: RefObject<HTMLElement | null>;
  listRef: RefObject<HTMLDivElement | null>;
  inputRef: RefObject<HTMLInputElement | null>;
  onSelectItem: (item: T) => void;
  onQueryChange?: ((trimmedQuery: string, isDirty: boolean) => void) | undefined;
  onCloseComplete?: ((reason: 'escape' | 'outside' | 'select' | 'toggle' | 'blur') => void) | undefined;
  rowHeightDesktop?: number | undefined;
  rowHeightMobile?: number | undefined;
}

export type ComboboxOptionEntry<T extends InPlaceComboboxItem> =
  | { readonly type: 'item'; readonly id: string; readonly item: T }
  | { readonly type: 'show-more'; readonly id: string; readonly remainingCount: number }
  | { readonly type: 'action'; readonly id: string; readonly action: InPlaceComboboxAction };

export interface UseInPlaceComboboxResult<T extends InPlaceComboboxItem> {
  isOpen: boolean;
  inputValue: string;
  isFilterDirty: boolean;
  showAll: boolean;
  shouldScroll: boolean;
  needsTruncation: boolean;
  remainingCount: number;
  visibleItems: readonly T[];
  options: readonly ComboboxOptionEntry<T>[];
  activeIndex: number;
  activeOptionId: string | undefined;
  listboxId: string;
  open: (initialValue: string, restoreFocusTarget?: HTMLElement | null) => void;
  close: (reason?: 'escape' | 'outside' | 'select' | 'toggle' | 'blur', restoreFocus?: boolean) => void;
  setActiveIndex: (index: number) => void;
  expandAll: () => void;
  handleInputChange: (nextValue: string) => void;
  handleInputKeyDown: (e: KeyboardEvent<HTMLInputElement>) => void;
}

const DESKTOP_ROW_H = 36;
const MOBILE_ROW_H = 44;
const MIN_FITTING_ROWS = 5;

function detectCoarseOrMobile(): boolean {
  if (typeof window === 'undefined') return false;
  const narrow = window.innerWidth <= 767;
  const coarse =
    typeof window.matchMedia === 'function' && window.matchMedia('(pointer: coarse)').matches;
  return narrow || coarse;
}

export function useInPlaceCombobox<T extends InPlaceComboboxItem>({
  items,
  footerActions,
  anchorRef,
  listRef,
  inputRef,
  onSelectItem,
  onQueryChange,
  onCloseComplete,
  rowHeightDesktop = DESKTOP_ROW_H,
  rowHeightMobile = MOBILE_ROW_H,
}: UseInPlaceComboboxOptions<T>): UseInPlaceComboboxResult<T> {
  const reactId = useId();
  const listboxId = `kb-combobox-listbox-${reactId}`;

  const [isOpen, setIsOpen] = useState(false);
  const [inputValue, setInputValue] = useState('');
  const [isFilterDirty, setIsFilterDirty] = useState(false);
  const [showAll, setShowAll] = useState(false);
  const [activeIndex, setActiveIndex] = useState(0);
  const [fittingRows, setFittingRows] = useState(12);
  const [isUltraShortViewport, setIsUltraShortViewport] = useState(false);

  const restoreFocusRef = useRef<HTMLElement | null>(null);
  const keyboardNavTickRef = useRef(0);

  const open = useCallback(
    (initialValue: string, restoreFocusTarget?: HTMLElement | null) => {
      restoreFocusRef.current = restoreFocusTarget ?? null;
      setInputValue(initialValue);
      setIsFilterDirty(false);
      setShowAll(false);
      const currentIdx = items.findIndex((item) => item.isCurrent);
      setActiveIndex(currentIdx >= 0 ? currentIdx : 0);
      setIsOpen(true);
    },
    [items],
  );

  const close = useCallback(
    (
      reason: 'escape' | 'outside' | 'select' | 'toggle' | 'blur' = 'outside',
      restoreFocus = false,
    ) => {
      setIsOpen(false);
      setIsFilterDirty(false);
      setShowAll(false);
      if (restoreFocus && restoreFocusRef.current?.isConnected) {
        restoreFocusRef.current.focus();
      }
      restoreFocusRef.current = null;
      onCloseComplete?.(reason);
    },
    [onCloseComplete],
  );

  useLayoutEffect(() => {
    if (!isOpen) return;
    const focusAndSelect = (): void => {
      const el = inputRef.current;
      if (!el) return;
      if (document.activeElement !== el) {
        el.focus();
      }
      el.select();
      el.scrollLeft = 0;
    };
    focusAndSelect();
    const rafId = requestAnimationFrame(focusAndSelect);
    return () => {
      cancelAnimationFrame(rafId);
    };
  }, [isOpen, inputRef]);

  const trimmedQuery = isFilterDirty ? inputValue.trim() : '';

  useEffect(() => {
    if (!isOpen) return;
    onQueryChange?.(trimmedQuery, isFilterDirty);
  }, [isOpen, trimmedQuery, isFilterDirty, onQueryChange]);

  const filteredItems = useMemo<readonly T[]>(() => {
    if (!isFilterDirty || !trimmedQuery) {
      return items;
    }
    const qLower = trimmedQuery.toLowerCase();
    return items.filter(
      (item) =>
        item.name.toLowerCase().includes(qLower) ||
        item.secondaryKey.toLowerCase().includes(qLower),
    );
  }, [items, isFilterDirty, trimmedQuery]);

  const recomputeViewportFit = useCallback(() => {
    if (!isOpen || typeof window === 'undefined') return;
    const rowHeightPx = detectCoarseOrMobile() ? rowHeightMobile : rowHeightDesktop;
    const viewportHeight = window.visualViewport?.height ?? window.innerHeight;
    const listRect = listRef.current?.getBoundingClientRect();
    const anchorRect = anchorRef.current?.getBoundingClientRect();

    let dropdownTop = 56;
    if (listRect && listRect.top > 0) {
      dropdownTop = listRect.top;
    } else if (anchorRect && anchorRect.bottom > 0) {
      dropdownTop = anchorRect.bottom + 4;
    }

    const maxDropdownHeightPx = Math.max(
      120,
      Math.floor(viewportHeight - 16 - dropdownTop),
    );
    listRef.current?.style.setProperty(
      '--kb-switcher-max-h',
      `${String(maxDropdownHeightPx)}px`,
    );

    const footerCount = footerActions.length;
    const hasDivider = footerCount > 0 && filteredItems.length > 0;
    const chromeAndFooterPx = 14 + (hasDivider ? 9 : 0) + footerCount * rowHeightPx;
    const availableForItemsPx = maxDropdownHeightPx - chromeAndFooterPx;
    const rawFitting = Math.floor(availableForItemsPx / rowHeightPx);

    setIsUltraShortViewport(availableForItemsPx < MIN_FITTING_ROWS * rowHeightPx);
    setFittingRows(Math.max(MIN_FITTING_ROWS, rawFitting));
  }, [
    isOpen,
    rowHeightMobile,
    rowHeightDesktop,
    listRef,
    anchorRef,
    footerActions.length,
    filteredItems.length,
  ]);

  useLayoutEffect(() => {
    if (!isOpen) return;
    recomputeViewportFit();
    window.addEventListener('resize', recomputeViewportFit);
    window.visualViewport?.addEventListener('resize', recomputeViewportFit);
    return () => {
      window.removeEventListener('resize', recomputeViewportFit);
      window.visualViewport?.removeEventListener('resize', recomputeViewportFit);
    };
  }, [isOpen, recomputeViewportFit]);

  const needsTruncation = filteredItems.length > fittingRows && !showAll;
  const visibleItems = useMemo<readonly T[]>(() => {
    if (!needsTruncation) {
      return filteredItems;
    }
    return filteredItems.slice(0, Math.max(1, fittingRows - 1));
  }, [needsTruncation, filteredItems, fittingRows]);

  const remainingCount = needsTruncation
    ? Math.max(0, filteredItems.length - visibleItems.length)
    : 0;

  const shouldScroll = showAll || isUltraShortViewport;

  const options = useMemo<readonly ComboboxOptionEntry<T>[]>(() => {
    const result: ComboboxOptionEntry<T>[] = visibleItems.map((item, idx) => ({
      type: 'item',
      id: `${listboxId}-opt-${String(idx)}-${item.id}`,
      item,
    }));
    if (needsTruncation) {
      result.push({
        type: 'show-more',
        id: `${listboxId}-show-more`,
        remainingCount,
      });
    }
    for (const action of footerActions) {
      result.push({
        type: 'action',
        id: `${listboxId}-action-${action.id}`,
        action,
      });
    }
    return result;
  }, [visibleItems, needsTruncation, remainingCount, footerActions, listboxId]);

  const clampedActiveIndex =
    options.length === 0
      ? -1
      : Math.min(Math.max(activeIndex, 0), options.length - 1);

  const activeOptionId =
    clampedActiveIndex >= 0 ? options[clampedActiveIndex]?.id : undefined;

  useEffect(() => {
    if (!isOpen || !activeOptionId || keyboardNavTickRef.current === 0) return;
    const optionEl = document.getElementById(activeOptionId);
    if (optionEl && typeof optionEl.scrollIntoView === 'function') {
      optionEl.scrollIntoView({ block: 'nearest' });
    }
  }, [isOpen, activeOptionId]);

  const expandAll = useCallback(() => {
    setShowAll(true);
    if (inputRef.current && document.activeElement !== inputRef.current) {
      inputRef.current.focus();
    }
  }, [inputRef]);

  const handleInputChange = useCallback((nextValue: string) => {
    setInputValue(nextValue);
    setIsFilterDirty(true);
    setShowAll(false);
    setActiveIndex(0);
  }, []);

  const handleInputKeyDown = useCallback(
    (e: KeyboardEvent<HTMLInputElement>) => {
      if (e.nativeEvent.isComposing || e.key === 'Process') {
        return;
      }

      if (e.key === 'Escape') {
        e.preventDefault();
        e.stopPropagation();
        close('escape', true);
        return;
      }

      if (e.key === 'ArrowDown') {
        e.preventDefault();
        if (options.length === 0) return;
        keyboardNavTickRef.current += 1;
        setActiveIndex((prev) => {
          const safePrev = Math.min(Math.max(prev, 0), options.length - 1);
          return safePrev < options.length - 1 ? safePrev + 1 : 0;
        });
        return;
      }

      if (e.key === 'ArrowUp') {
        e.preventDefault();
        if (options.length === 0) return;
        keyboardNavTickRef.current += 1;
        setActiveIndex((prev) => {
          const safePrev = Math.min(Math.max(prev, 0), options.length - 1);
          return safePrev > 0 ? safePrev - 1 : options.length - 1;
        });
        return;
      }

      if (e.key === 'Enter') {
        if (options.length === 0 || clampedActiveIndex < 0) {
          return;
        }
        const selected = options[clampedActiveIndex];
        if (!selected) return;
        e.preventDefault();
        if (selected.type === 'item') {
          close('select', false);
          onSelectItem(selected.item);
        } else if (selected.type === 'show-more') {
          expandAll();
        } else {
          close('select', false);
          selected.action.onSelect();
        }
      }
    },
    [options, clampedActiveIndex, close, onSelectItem, expandAll],
  );

  return {
    isOpen,
    inputValue,
    isFilterDirty,
    showAll,
    shouldScroll,
    needsTruncation,
    remainingCount,
    visibleItems,
    options,
    activeIndex: clampedActiveIndex,
    activeOptionId,
    listboxId,
    open,
    close,
    setActiveIndex,
    expandAll,
    handleInputChange,
    handleInputKeyDown,
  };
}
