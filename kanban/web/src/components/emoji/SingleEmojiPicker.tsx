/**
 * Reusable SingleEmojiPicker component (KAN-582).
 *
 * Provides curated workflow/status/priority emojis, keyword search, validated custom
 * paste/input (1-2 emoji grapheme clusters, <= 32 UTF-8 bytes, rejecting lone UTF-16
 * surrogates, ASCII/HTML tags, whitespace, and C0/C1/BiDi controls), and 1-click reset
 * ("Use group default") with zero image upload and zero inline styles (strict CSP).
 */

import React, { useId, useMemo, useRef, useState, type JSX } from 'react';
import { isTopLevelOverlayOpen } from '../../hooks/useBackdropDismiss';
import { useOutsideClickDismiss } from '../../hooks/useOutsideClickDismiss';
import './SingleEmojiPicker.css';

export interface CuratedEmojiOption {
  readonly id: string;
  readonly emoji: string;
  readonly label: string;
  readonly keywords: readonly string[];
}

export const WORKFLOW_AND_PRIORITY_EMOJIS: readonly CuratedEmojiOption[] = Object.freeze([
  { id: 'idea', emoji: '💡', label: 'Idea / Brainstorm', keywords: ['idea', 'bulb', 'crazy', 'spark', 'brainstorm'] },
  { id: 'backlog', emoji: '🗂️', label: 'Backlog', keywords: ['backlog', 'dividers', 'archive', 'queue'] },
  { id: 'todo', emoji: '📋', label: 'Todo / Unstarted', keywords: ['todo', 'clipboard', 'unstarted', 'plan'] },
  { id: 'started', emoji: '⚙️', label: 'In Progress', keywords: ['progress', 'started', 'gear', 'active', 'work'] },
  { id: 'review', emoji: '👀', label: 'In Review', keywords: ['review', 'eyes', 'pr', 'inspect'] },
  { id: 'qa', emoji: '🧪', label: 'QA / Testing', keywords: ['qa', 'test', 'tube', 'verify', 'experiment'] },
  { id: 'blocked', emoji: '🚧', label: 'Blocked / WIP', keywords: ['blocked', 'wip', 'construction', 'barrier'] },
  { id: 'waiting', emoji: '⏳', label: 'Waiting / Hold', keywords: ['waiting', 'hourglass', 'hold', 'pending'] },
  { id: 'rocket', emoji: '🚀', label: 'Ready / Deploy', keywords: ['rocket', 'deploy', 'release', 'launch', 'ship'] },
  { id: 'done', emoji: '✅', label: 'Completed / Done', keywords: ['done', 'completed', 'check', 'pass'] },
  { id: 'shipped', emoji: '🎉', label: 'Shipped', keywords: ['shipped', 'party', 'celebrate', 'live'] },
  { id: 'cancelled', emoji: '🚫', label: 'Cancelled', keywords: ['cancelled', 'cancel', 'prohibited', 'wontfix'] },
  { id: 'icebox', emoji: '🧊', label: 'Icebox / Frozen', keywords: ['ice', 'frozen', 'icebox', 'later'] },
  { id: 'triage', emoji: '🔍', label: 'Triage / Investigate', keywords: ['triage', 'search', 'investigate', 'audit'] },
  { id: 'security', emoji: '🛡️', label: 'Security Gate', keywords: ['security', 'shield', 'gate', 'hardened'] },
  { id: 'agent', emoji: '🤖', label: 'Agent / Automated', keywords: ['agent', 'bot', 'ai', 'automated'] },
  { id: 'spec', emoji: '📝', label: 'Draft / Spec', keywords: ['draft', 'spec', 'memo', 'note'] },
  { id: 'bug', emoji: '🐛', label: 'Bug / Defect', keywords: ['bug', 'defect', 'fix'] },
  { id: 'fire', emoji: '🔥', label: 'Urgent / Fire', keywords: ['urgent', 'fire', 'hot', 'critical', 'p0'] },
  { id: 'bolt', emoji: '⚡', label: 'High / Fast', keywords: ['high', 'lightning', 'bolt', 'fast', 'p1'] },
  { id: 'diamond', emoji: '🔹', label: 'Medium', keywords: ['medium', 'diamond', 'normal', 'p2'] },
  { id: 'sleep', emoji: '💤', label: 'Low', keywords: ['low', 'sleep', 'minor', 'p3'] },
  { id: 'red', emoji: '🔴', label: 'Red Circle', keywords: ['red', 'critical', 'alert'] },
  { id: 'orange', emoji: '🟠', label: 'Orange Circle', keywords: ['orange', 'high', 'warn'] },
  { id: 'yellow', emoji: '🟡', label: 'Yellow Circle', keywords: ['yellow', 'medium', 'caution'] },
  { id: 'blue', emoji: '🔵', label: 'Blue Circle', keywords: ['blue', 'info', 'low'] },
  { id: 'green', emoji: '🟢', label: 'Green Circle', keywords: ['green', 'ok', 'healthy'] },
  { id: 'star', emoji: '⭐', label: 'Star / Default', keywords: ['star', 'favorite', 'highlight', 'top'] },
]);

export const QUICK_PRIORITY_EMOJIS: readonly string[] = Object.freeze([
  '🔴',
  '🟠',
  '🟡',
  '🔵',
  '✅',
  '🔥',
  '⚡',
  '⏳',
]);

const FORBIDDEN_EMOJI_CODEPOINTS: ReadonlySet<number> = new Set([
  0x00ad,
  0x061c,
  0x200b,
  0x200c,
  0x200e,
  0x200f,
  0xfeff,
]);

export interface CustomEmojiValidationResult {
  readonly ok: boolean;
  readonly error?: string;
  readonly value?: string;
}

/**
 * Validates 1..2 emoji grapheme clusters (<= 32 UTF-8 bytes), rejecting UTF-16 lone surrogates,
 * C0/C1/BiDi controls, HTML angle brackets, whitespace, and ASCII letters/digits.
 */
export function validateCustomEmojiInput(input: string): CustomEmojiValidationResult {
  if (typeof input !== 'string' || input.length === 0) {
    return { ok: false, error: 'Enter 1 or 2 emoji characters.' };
  }

  for (let i = 0; i < input.length; i += 1) {
    const code = input.charCodeAt(i);
    if (code >= 0xd800 && code <= 0xdbff) {
      const next = input.charCodeAt(i + 1);
      if (!(next >= 0xdc00 && next <= 0xdfff)) {
        return { ok: false, error: 'Emoji contains a forbidden UTF-16 lone surrogate.' };
      }
      i += 1;
    } else if (code >= 0xdc00 && code <= 0xdfff) {
      return { ok: false, error: 'Emoji contains a forbidden UTF-16 lone surrogate.' };
    }
    if (code <= 0x1f || (code >= 0x7f && code <= 0x9f)) {
      return { ok: false, error: 'Control characters are not allowed.' };
    }
    if (
      FORBIDDEN_EMOJI_CODEPOINTS.has(code) ||
      (code >= 0x202a && code <= 0x202e) ||
      (code >= 0x2066 && code <= 0x2069)
    ) {
      return { ok: false, error: 'Bidirectional or invisible control characters are not allowed.' };
    }
  }

  if (input.includes('<') || input.includes('>')) {
    return { ok: false, error: 'HTML tags and angle brackets are not allowed.' };
  }

  if (/\s/.test(input)) {
    return { ok: false, error: 'Whitespace is not allowed in custom emojis.' };
  }

  // Reject plain ASCII letters/punctuation unless part of a valid keycap ([0-9#*] + optional FE0F + 20E3)
  const strippedKeycaps = input.replace(/[0-9#*]\uFE0F?\u20E3/g, '');
  if (/[\x20-\x7E]/.test(strippedKeycaps)) {
    return { ok: false, error: 'Enter emoji characters only (no plain text or symbols).' };
  }

  const utf8Bytes = new TextEncoder().encode(input).length;
  if (utf8Bytes < 1 || utf8Bytes > 32) {
    return { ok: false, error: 'Emoji must be between 1 and 32 UTF-8 bytes.' };
  }

  let clusterCount = 0;
  if (typeof Intl !== 'undefined' && typeof Intl.Segmenter === 'function') {
    const segmenter = new Intl.Segmenter(undefined, { granularity: 'grapheme' });
    const segments = Array.from(segmenter.segment(input));
    clusterCount = segments.length;
    for (const seg of segments) {
      if (
        !/[\p{Extended_Pictographic}\p{Regional_Indicator}]/u.test(seg.segment) &&
        !/^[0-9#*]\uFE0F?\u20E3$/.test(seg.segment) &&
        !/^[©®™‼⁉↔↕▪▫▶◀◻◼☀-⛿✀-➿⬅-⬇⬛⬜⭐⭕〰〽㊗㊙]\uFE0F?$/u.test(seg.segment)
      ) {
        return { ok: false, error: 'Enter valid emoji characters only.' };
      }
    }
    /* v8 ignore start */
  } else {
    clusterCount = Array.from(input).length;
  }
  /* v8 ignore stop */

  if (clusterCount < 1 || clusterCount > 2) {
    return { ok: false, error: 'Enter at most 2 emoji grapheme clusters.' };
  }

  return { ok: true, value: input };
}

export interface SingleEmojiPickerProps {
  value: string | null | undefined;
  onChange: (emoji: string | null) => void;
  defaultEmoji?: string | undefined;
  resetLabel?: string | undefined;
  label?: string | undefined;
  disabled?: boolean | undefined;
  testId?: string | undefined;
  inputTestId?: string | undefined;
  inputAriaLabel?: string | undefined;
  paletteTestId?: string | undefined;
  quickEmojiBtnTestIdPrefix?: string | undefined;
  className?: string | undefined;
}

export function SingleEmojiPicker({
  value,
  onChange,
  defaultEmoji = '⚙️',
  resetLabel = 'Use group default',
  label = 'Custom emoji',
  disabled = false,
  testId = 'single-emoji-picker',
  inputTestId,
  inputAriaLabel,
  paletteTestId,
  quickEmojiBtnTestIdPrefix,
  className = '',
}: SingleEmojiPickerProps): JSX.Element {
  const baseId = useId();
  const rootRef = useRef<HTMLDivElement | null>(null);
  const [isOpen, setIsOpen] = useState(false);
  const [searchQuery, setSearchQuery] = useState('');
  const [pasteValue, setPasteValue] = useState('');
  const [validationError, setValidationError] = useState<string | null>(null);

  const normalizedValue = value && value.trim().length > 0 ? value.trim() : null;
  const displayEmoji = normalizedValue ?? defaultEmoji;

  useOutsideClickDismiss({
    isOpen,
    refs: [rootRef],
    onDismiss: () => {
      setIsOpen(false);
      setValidationError(null);
    },
    shouldIgnoreTarget: () => isTopLevelOverlayOpen(),
  });

  const filteredOptions = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    if (!q) return WORKFLOW_AND_PRIORITY_EMOJIS;
    return WORKFLOW_AND_PRIORITY_EMOJIS.filter(
      (opt) =>
        opt.label.toLowerCase().includes(q) ||
        opt.keywords.some((kw) => kw.includes(q)) ||
        opt.emoji.includes(q),
    );
  }, [searchQuery]);

  const handleSelectEmoji = (emoji: string): void => {
    setValidationError(null);
    setPasteValue(emoji);
    onChange(emoji);
    setIsOpen(false);
  };

  const handleReset = (): void => {
    setValidationError(null);
    setPasteValue('');
    onChange(null);
    setIsOpen(false);
  };

  const handleApplyPaste = (): void => {
    if (pasteValue.trim().length === 0) {
      handleReset();
      return;
    }
    const res = validateCustomEmojiInput(pasteValue);
    if (!res.ok || !res.value) {
      setValidationError(res.error ?? 'Invalid custom emoji.');
      return;
    }
    setValidationError(null);
    onChange(res.value);
    setIsOpen(false);
  };

  return (
    <div
      ref={rootRef}
      className={['single-emoji-picker', className].filter(Boolean).join(' ')}
      data-testid={testId}
      onKeyDown={(e) => {
        if (e.key === 'Escape' && isOpen) {
          e.preventDefault();
          e.stopPropagation();
          setIsOpen(false);
          setValidationError(null);
        }
      }}
    >
      <div className="single-emoji-picker__controls">
        {inputTestId ? (
          <input
            id={inputTestId}
            type="text"
            aria-label={inputAriaLabel ?? label}
            data-testid={inputTestId}
            className="kb-input single-emoji-picker__direct-input"
            placeholder={`Emoji (${defaultEmoji})`}
            value={value ?? ''}
            disabled={disabled}
            onChange={(e) => {
              const raw = e.target.value;
              onChange(raw.length > 0 ? raw : null);
              if (raw.length > 0) {
                const check = validateCustomEmojiInput(raw);
                setValidationError(check.ok ? null : (check.error ?? null));
              } else {
                setValidationError(null);
              }
            }}
          />
        ) : null}

        <button
          type="button"
          className={`single-emoji-picker__trigger ${normalizedValue ? 'single-emoji-picker__trigger--custom' : ''}`}
          data-testid={`${testId}-trigger`}
          aria-label={`${label}: ${normalizedValue ? `${normalizedValue} (custom)` : `${defaultEmoji} (default)`}`}
          aria-haspopup="dialog"
          aria-expanded={isOpen}
          disabled={disabled}
          onClick={() => {
            setIsOpen((prev) => {
              const next = !prev;
              if (next) {
                setPasteValue(normalizedValue ?? '');
                setSearchQuery('');
                setValidationError(null);
              }
              return next;
            });
          }}
        >
          <span className="single-emoji-picker__glyph" aria-hidden="true">
            {displayEmoji}
          </span>
          <span className="single-emoji-picker__mode">
            {normalizedValue ? 'Custom' : 'Default'}
          </span>
          <span className="single-emoji-picker__chevron" aria-hidden="true">
            {isOpen ? '▴' : '▾'}
          </span>
        </button>

        {normalizedValue && (
          <button
            type="button"
            className="single-emoji-picker__inline-reset"
            data-testid={`${testId}-inline-reset`}
            title={resetLabel}
            aria-label={resetLabel}
            disabled={disabled}
            onClick={handleReset}
          >
            {resetLabel}
          </button>
        )}
      </div>

      {paletteTestId && (
        <div className="kb-priority-emoji-palette" data-testid={paletteTestId}>
          {QUICK_PRIORITY_EMOJIS.map((emoji) => (
            <button
              key={emoji}
              type="button"
              className={`kb-priority-emoji-btn ${normalizedValue === emoji ? 'kb-priority-emoji-btn--active' : ''}`}
              data-testid={quickEmojiBtnTestIdPrefix ? `${quickEmojiBtnTestIdPrefix}${emoji}` : undefined}
              disabled={disabled}
              onClick={() => {
                setValidationError(null);
                onChange(emoji);
              }}
              title={`Select ${emoji}`}
            >
              {emoji}
            </button>
          ))}
        </div>
      )}

      {validationError && !isOpen && (
        <div
          role="alert"
          className="single-emoji-picker__error"
          data-testid={`${testId}-inline-error`}
        >
          {validationError}
        </div>
      )}

      {isOpen && (
        <div
          role="dialog"
          aria-label={`${label} picker`}
          className="single-emoji-picker__popover"
          data-testid={`${testId}-popover`}
        >
          <div className="single-emoji-picker__search-row">
            <label htmlFor={`${baseId}-search`} className="kb-visually-hidden">
              Search emojis
            </label>
            <input
              id={`${baseId}-search`}
              type="search"
              className="single-emoji-picker__input"
              data-testid={`${testId}-search`}
              maxLength={64}
              placeholder="Search workflow & status emojis..."
              value={searchQuery}
              onChange={(e) => {
                setSearchQuery(e.target.value);
              }}
            />
          </div>

          <div
            className="single-emoji-picker__grid"
            role="group"
            aria-label="Curated workflow and status emojis"
          >
            {filteredOptions.map((item) => {
              const isSelected = normalizedValue === item.emoji;
              return (
                <button
                  key={item.id}
                  type="button"
                  className={`single-emoji-picker__emoji-btn ${isSelected ? 'single-emoji-picker__emoji-btn--selected' : ''}`}
                  data-testid={`${testId}-option-${item.id}`}
                  data-emoji={item.emoji}
                  aria-label={`Select ${item.label} ${item.emoji}`}
                  aria-pressed={isSelected}
                  title={`${item.label} (${item.emoji})`}
                  onClick={() => {
                    handleSelectEmoji(item.emoji);
                  }}
                >
                  <span aria-hidden="true">{item.emoji}</span>
                </button>
              );
            })}
            {filteredOptions.length === 0 && (
              <div className="single-emoji-picker__empty" data-testid={`${testId}-empty`}>
                No matching emojis. Paste one below.
              </div>
            )}
          </div>

          <div className="single-emoji-picker__paste-section">
            <label htmlFor={`${baseId}-paste`} className="single-emoji-picker__paste-label">
              Paste custom emoji (1-2 graphemes)
            </label>
            <div className="single-emoji-picker__paste-row">
              <input
                id={`${baseId}-paste`}
                type="text"
                className="single-emoji-picker__input"
                data-testid={`${testId}-paste-input`}
                maxLength={16}
                placeholder={`e.g. 💡 or 🧪✨`}
                value={pasteValue}
                aria-invalid={validationError ? 'true' : undefined}
                onChange={(e) => {
                  const next = e.target.value;
                  setPasteValue(next);
                  if (next.length === 0) {
                    setValidationError(null);
                  } else {
                    const check = validateCustomEmojiInput(next);
                    setValidationError(check.ok ? null : (check.error ?? 'Invalid emoji.'));
                  }
                }}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') {
                    e.preventDefault();
                    e.stopPropagation();
                    handleApplyPaste();
                  }
                }}
              />
              <button
                type="button"
                className="kb-btn kb-btn-primary single-emoji-picker__apply-btn"
                data-testid={`${testId}-apply-btn`}
                onClick={handleApplyPaste}
              >
                Apply
              </button>
            </div>
            {validationError && (
              <div
                role="alert"
                className="single-emoji-picker__error"
                data-testid={`${testId}-error`}
              >
                {validationError}
              </div>
            )}
          </div>

          <div className="single-emoji-picker__footer">
            <button
              type="button"
              className="kb-btn kb-btn-secondary single-emoji-picker__reset-btn"
              data-testid={`${testId}-reset-btn`}
              onClick={handleReset}
            >
              <span aria-hidden="true">{defaultEmoji}</span> {resetLabel}
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
