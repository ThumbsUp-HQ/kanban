/**
 * Shared WAI-ARIA 1.2 In-Place Switcher Dropdown Listbox (KAN-575).
 * Renders entity options with <mark> substring highlights, dynamic
 * "Show more (N more)..." truncation option, and footer action options
 * with zero nested interactive elements and zero inline styles.
 */

import React, { type JSX, type RefObject } from 'react';
import { EntityAvatar } from './EntityAvatar';
import {
  splitHighlightedMatch,
  type ComboboxOptionEntry,
  type InPlaceComboboxAction,
  type InPlaceComboboxItem,
} from './useInPlaceCombobox';
import './InPlaceEntitySwitcher.css';

export interface InPlaceSwitcherDropdownProps<T extends InPlaceComboboxItem> {
  listRef: RefObject<HTMLDivElement | null>;
  listboxId: string;
  ariaLabel: string;
  testId: string;
  className?: string | undefined;
  options: readonly ComboboxOptionEntry<T>[];
  activeIndex: number;
  shouldScroll: boolean;
  query: string;
  isFilterDirty: boolean;
  emptyMessage?: string | undefined;
  showMoreTestId?: string | undefined;
  shortcutHint?: string | undefined;
  getItemTestId: (item: T) => string;
  onHoverIndex: (index: number) => void;
  onSelectItem: (item: T) => void;
  onShowMore: () => void;
  onSelectAction: (action: InPlaceComboboxAction) => void;
}

function renderHighlightedSegments(
  text: string,
  query: string,
  isFilterDirty: boolean,
): JSX.Element {
  const segments = splitHighlightedMatch(text, query, isFilterDirty);
  return (
    <>
      {segments.map((seg, idx) =>
        seg.isMatch ? (
          <mark key={`${String(idx)}-${seg.text}`} className="kb-switcher-match">
            {seg.text}
          </mark>
        ) : (
          <React.Fragment key={`${String(idx)}-${seg.text}`}>
            {seg.text}
          </React.Fragment>
        ),
      )}
    </>
  );
}

export function InPlaceSwitcherDropdown<T extends InPlaceComboboxItem>({
  listRef,
  listboxId,
  ariaLabel,
  testId,
  className,
  options,
  activeIndex,
  shouldScroll,
  query,
  isFilterDirty,
  emptyMessage = 'No matching items',
  showMoreTestId,
  shortcutHint,
  getItemTestId,
  onHoverIndex,
  onSelectItem,
  onShowMore,
  onSelectAction,
}: InPlaceSwitcherDropdownProps<T>): JSX.Element {
  const itemOptions = options.filter(
    (o): o is Extract<ComboboxOptionEntry<T>, { type: 'item' }> => o.type === 'item',
  );
  const showMoreEntry = options.find(
    (o): o is Extract<ComboboxOptionEntry<T>, { type: 'show-more' }> =>
      o.type === 'show-more',
  );
  const actionOptions = options.filter(
    (o): o is Extract<ComboboxOptionEntry<T>, { type: 'action' }> =>
      o.type === 'action',
  );

  const hasEntitiesOrEmpty = itemOptions.length > 0 || isFilterDirty;
  const resolvedShowMoreTestId = showMoreTestId ?? `${testId}-show-more-option`;

  let runningIndex = 0;

  return (
    <>
      <div
        ref={listRef}
        id={listboxId}
        role="listbox"
        aria-label={ariaLabel}
        data-testid={testId}
        className={`kb-switcher-listbox ${
          shouldScroll ? 'kb-switcher-listbox--scroll' : 'kb-switcher-listbox--fit'
        } ${className ?? ''}`}
        onMouseDown={(e) => {
          e.preventDefault();
        }}
      >
      {itemOptions.map((entry) => {
        const optionIdx = runningIndex++;
        const isHighlighted = optionIdx === activeIndex;
        const { item } = entry;
        const isCurrent = Boolean(item.isCurrent);
        const showSecondaryKey =
          Boolean(item.secondaryKey) &&
          item.secondaryKey.toLowerCase() !== item.name.toLowerCase();

        return (
          <div
            key={entry.id}
            id={entry.id}
            role="option"
            aria-selected={isCurrent}
            tabIndex={-1}
            data-testid={getItemTestId(item)}
            className={`kb-switcher-option ${
              isCurrent ? 'kb-switcher-option--current' : ''
            } ${isHighlighted ? 'kb-switcher-option--active' : ''}`}
            onMouseDown={(e) => {
              e.preventDefault();
            }}
            onMouseEnter={() => {
              onHoverIndex(optionIdx);
            }}
            onClick={() => {
              onSelectItem(item);
            }}
            onKeyDown={(e) => {
              if (e.key === 'Enter' || e.key === ' ') {
                e.preventDefault();
                onSelectItem(item);
              }
            }}
          >
            <span className="kb-switcher-option-main">
              <EntityAvatar
                name={item.name}
                identifier={item.avatarIdentifier ?? undefined}
                iconType={item.iconType ?? 'letters'}
                iconEmoji={item.iconEmoji}
                iconUrl={item.iconUrl}
                size="sm"
              />
              <span className="kb-switcher-option-name" title={item.name}>
                {renderHighlightedSegments(item.name, query, isFilterDirty)}
              </span>
              {showSecondaryKey && (
                <span className="kb-switcher-option-key" title={item.secondaryKey}>
                  {renderHighlightedSegments(item.secondaryKey, query, isFilterDirty)}
                </span>
              )}
            </span>
            {isCurrent && (
              <span className="kb-switcher-option-check" aria-hidden="true">
                ✓
              </span>
            )}
          </div>
        );
      })}

      {itemOptions.length === 0 && (
        <div role="presentation" className="kb-switcher-empty">
          {emptyMessage}
        </div>
      )}

      {showMoreEntry && (
        (() => {
          const showMoreIdx = runningIndex++;
          const isHighlighted = showMoreIdx === activeIndex;
          return (
            <div
              key={showMoreEntry.id}
              id={showMoreEntry.id}
              role="option"
              aria-selected={false}
              tabIndex={-1}
              data-testid={resolvedShowMoreTestId}
              className={`kb-switcher-option kb-switcher-show-more ${
                isHighlighted ? 'kb-switcher-option--active' : ''
              }`}
              onMouseDown={(e) => {
                e.preventDefault();
              }}
              onMouseEnter={() => {
                onHoverIndex(showMoreIdx);
              }}
              onClick={onShowMore}
              onKeyDown={(e) => {
                if (e.key === 'Enter' || e.key === ' ') {
                  e.preventDefault();
                  onShowMore();
                }
              }}
            >
              <span>
                {`Show more (${String(showMoreEntry.remainingCount)} more)...`}
              </span>
            </div>
          );
        })()
      )}

      {actionOptions.length > 0 && hasEntitiesOrEmpty && (
        <div
          role="presentation"
          aria-hidden="true"
          className="kb-switcher-divider"
        />
      )}

      {actionOptions.map((entry) => {
        const actionIdx = runningIndex++;
        const isHighlighted = actionIdx === activeIndex;
        const { action } = entry;
        return (
          <div
            key={entry.id}
            id={entry.id}
            role="option"
            aria-selected={false}
            tabIndex={-1}
            data-testid={action.testId}
            className={`kb-switcher-option ${
              action.kind === 'create' ? 'kb-switcher-option--create' : ''
            } ${isHighlighted ? 'kb-switcher-option--active' : ''}`}
            onMouseDown={(e) => {
              e.preventDefault();
            }}
            onMouseEnter={() => {
              onHoverIndex(actionIdx);
            }}
            onClick={() => {
              onSelectAction(action);
            }}
            onKeyDown={(e) => {
              if (e.key === 'Enter' || e.key === ' ') {
                e.preventDefault();
                onSelectAction(action);
              }
            }}
          >
            <span className="kb-switcher-option-main">
              {action.icon && (
                <span className="kb-switcher-option-icon" aria-hidden="true">
                  {action.icon}
                </span>
              )}
              <span className="kb-switcher-option-name">{action.label}</span>
            </span>
          </div>
        );
      })}
      {shortcutHint && (
        <div role="presentation" className="kb-switcher-footer">
          <span>Shortcut:</span>
          <kbd className="kb-switcher-kbd">{shortcutHint}</kbd>
        </div>
      )}
      </div>
      <div role="status" aria-live="polite" className="kb-switcher-sr-only">
        {itemOptions.length === 0 ? emptyMessage : ''}
      </div>
    </>
  );
}
