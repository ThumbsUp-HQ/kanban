// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import React, { useState } from 'react';
import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import {
  SingleEmojiPicker,
  validateCustomEmojiInput,
} from '../SingleEmojiPicker';

describe('validateCustomEmojiInput (KAN-582)', () => {
  it('accepts 1 or 2 valid emoji grapheme clusters <= 32 UTF-8 bytes', () => {
    for (const valid of ['💡', '⚙️', '🧪✨', '1️⃣', '#️⃣', '🇺🇸', '⭐']) {
      const res = validateCustomEmojiInput(valid);
      expect(res.ok, `Expected ${valid} to be valid`).toBe(true);
      expect(res.value).toBe(valid);
    }
  });

  it('rejects empty, ASCII, HTML tags, whitespace, controls, BiDi, lone surrogates, >2 clusters, and >32 bytes', () => {
    expect(validateCustomEmojiInput('').ok).toBe(false);
    expect(validateCustomEmojiInput('abc').ok).toBe(false);
    expect(validateCustomEmojiInput('<script>').error).toMatch(/HTML tags/i);
    expect(validateCustomEmojiInput('💡 ').error).toMatch(/Whitespace/i);
    expect(validateCustomEmojiInput('💡\x00').error).toMatch(/Control/i);
    expect(validateCustomEmojiInput('\u202e💡').error).toMatch(/Bidirectional/i);
    expect(validateCustomEmojiInput('💡\u200b').error).toMatch(/Bidirectional|invisible/i);
    expect(validateCustomEmojiInput('\ud83d').error).toMatch(/surrogate/i);
    expect(validateCustomEmojiInput('\udfff').error).toMatch(/surrogate/i);
    expect(validateCustomEmojiInput('💡🚀✨').error).toMatch(/at most 2/i);
    expect(validateCustomEmojiInput('👨‍👩‍👧‍👦👨‍👩‍👧‍👦').error).toMatch(/32 UTF-8 bytes/i);
    expect(validateCustomEmojiInput('\u0301').ok).toBe(false);
  });
});

describe('SingleEmojiPicker component (KAN-582)', () => {
  function Harness({
    initial = null,
    disabled = false,
    withDirectInput = false,
  }: {
    initial?: string | null;
    disabled?: boolean;
    withDirectInput?: boolean;
  }) {
    const [val, setVal] = useState<string | null>(initial);
    return (
      <div>
        <span data-testid="current-val">{val ?? 'NULL'}</span>
        <SingleEmojiPicker
          value={val}
          onChange={setVal}
          defaultEmoji="⚙️"
          resetLabel="Use group default"
          label="Workflow state emoji"
          disabled={disabled}
          testId="emj-picker"
          inputTestId={withDirectInput ? 'emj-direct-input' : undefined}
          paletteTestId={withDirectInput ? 'emj-palette' : undefined}
          quickEmojiBtnTestIdPrefix={withDirectInput ? 'emj-quick-' : undefined}
        />
      </div>
    );
  }

  it('opens popover, filters curated emojis by keyword, selects 💡, and resets to group default', () => {
    render(<Harness />);
    const trigger = screen.getByTestId('emj-picker-trigger');
    expect(trigger.textContent).toContain('⚙️');
    expect(trigger.textContent).toContain('Default');

    fireEvent.click(trigger);
    expect(screen.getByTestId('emj-picker-popover')).toBeDefined();

    // Search for "crazy" -> matches 💡 Idea / Brainstorm
    const searchInput = screen.getByTestId('emj-picker-search');
    fireEvent.change(searchInput, { target: { value: 'crazy' } });
    const ideaBtn = screen.getByTestId('emj-picker-option-idea');
    expect(ideaBtn).toBeDefined();

    // Search with no match shows empty message
    fireEvent.change(searchInput, { target: { value: 'zzzz-no-match' } });
    expect(screen.getByTestId('emj-picker-empty')).toBeDefined();

    // Clear search and select 💡
    fireEvent.change(searchInput, { target: { value: 'idea' } });
    fireEvent.click(screen.getByTestId('emj-picker-option-idea'));

    expect(screen.queryByTestId('emj-picker-popover')).toBeNull();
    expect(screen.getByTestId('current-val').textContent).toBe('💡');
    expect(screen.getByTestId('emj-picker-trigger').textContent).toContain('💡');
    expect(screen.getByTestId('emj-picker-trigger').textContent).toContain('Custom');

    // 1-click inline reset button restores group default (null)
    fireEvent.click(screen.getByTestId('emj-picker-inline-reset'));
    expect(screen.getByTestId('current-val').textContent).toBe('NULL');
  });

  it('validates custom paste input, supports Enter key apply, empty paste reset, Escape, and popover reset', () => {
    render(<Harness initial="🚀" />);
    fireEvent.click(screen.getByTestId('emj-picker-trigger'));

    const pasteInput = screen.getByTestId('emj-picker-paste-input');
    // Hostile paste -> error shown and Apply blocked
    fireEvent.change(pasteInput, { target: { value: '<script>' } });
    expect(screen.getByTestId('emj-picker-error')).toBeDefined();
    fireEvent.click(screen.getByTestId('emj-picker-apply-btn'));
    expect(screen.getByTestId('current-val').textContent).toBe('🚀');

    // Valid 2-grapheme paste + non-Enter key (no-op) + Enter key -> applies and closes
    fireEvent.change(pasteInput, { target: { value: '🧪✨' } });
    expect(screen.queryByTestId('emj-picker-error')).toBeNull();
    fireEvent.keyDown(pasteInput, { key: 'a' });
    fireEvent.keyDown(pasteInput, { key: 'Enter' });
    expect(screen.getByTestId('current-val').textContent).toBe('🧪✨');

    // Reopen and reset via empty paste + Apply
    fireEvent.click(screen.getByTestId('emj-picker-trigger'));
    fireEvent.change(screen.getByTestId('emj-picker-paste-input'), { target: { value: '' } });
    fireEvent.click(screen.getByTestId('emj-picker-apply-btn'));
    expect(screen.getByTestId('current-val').textContent).toBe('NULL');

    // Reopen and dismiss via Escape
    fireEvent.click(screen.getByTestId('emj-picker-trigger'));
    expect(screen.getByTestId('emj-picker-popover')).toBeDefined();
    fireEvent.keyDown(screen.getByTestId('emj-picker'), { key: 'Escape' });
    expect(screen.queryByTestId('emj-picker-popover')).toBeNull();

    // Reopen and click footer "Use group default" button
    fireEvent.click(screen.getByTestId('emj-picker-trigger'));
    fireEvent.click(screen.getByTestId('emj-picker-reset-btn'));
    expect(screen.getByTestId('current-val').textContent).toBe('NULL');
  });

  it('supports direct input, quick palette buttons, outside click dismiss, and disabled guard', () => {
    const onChange = vi.fn();
    const { rerender } = render(
      <div>
        <button type="button" data-testid="outside-area">
          Outside
        </button>
        <Harness withDirectInput />
      </div>,
    );

    const directInput = screen.getByTestId('emj-direct-input');
    fireEvent.change(directInput, { target: { value: 'bad' } });
    expect(screen.getByTestId('emj-picker-inline-error')).toBeDefined();

    fireEvent.change(directInput, { target: { value: '💡' } });
    expect(screen.queryByTestId('emj-picker-inline-error')).toBeNull();
    expect(screen.getByTestId('current-val').textContent).toBe('💡');

    fireEvent.change(directInput, { target: { value: '' } });
    expect(screen.queryByTestId('emj-picker-inline-error')).toBeNull();

    // Open popover, toggle closed via trigger click, then reopen and dismiss via outside pointerdown + pointerup
    fireEvent.click(screen.getByTestId('emj-picker-trigger'));
    expect(screen.getByTestId('emj-picker-popover')).toBeDefined();
    fireEvent.click(screen.getByTestId('emj-picker-trigger'));
    expect(screen.queryByTestId('emj-picker-popover')).toBeNull();
    fireEvent.click(screen.getByTestId('emj-picker-trigger'));
    expect(screen.getByTestId('emj-picker-popover')).toBeDefined();
    fireEvent.pointerDown(screen.getByTestId('outside-area'));
    fireEvent.pointerUp(screen.getByTestId('outside-area'));
    expect(screen.queryByTestId('emj-picker-popover')).toBeNull();

    fireEvent.click(screen.getByTestId('emj-quick-🔥'));
    expect(screen.getByTestId('current-val').textContent).toBe('🔥');

    rerender(
      <SingleEmojiPicker
        value="🔥"
        onChange={onChange}
        disabled
        paletteTestId="pal-no-prefix"
        testId="disabled-picker"
      />,
    );
    expect(screen.getByTestId('pal-no-prefix')).toBeDefined();
    expect(screen.getByTestId('disabled-picker-trigger').hasAttribute('disabled')).toBe(true);
    expect(onChange).not.toHaveBeenCalled();
  });
});
