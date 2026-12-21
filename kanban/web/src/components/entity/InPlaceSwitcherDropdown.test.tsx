import React, { useRef } from 'react';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, act } from '@testing-library/react';
import {
  splitHighlightedMatch,
  useInPlaceCombobox,
  type InPlaceComboboxItem,
  type InPlaceComboboxAction,
} from './useInPlaceCombobox';
import { InPlaceSwitcherDropdown } from './InPlaceSwitcherDropdown';
import {
  fetchProjectsForSwitcher,
  fetchWorkspacesForSwitcher,
} from './switcherApi';

function buildItems(count: number): InPlaceComboboxItem[] {
  const items: InPlaceComboboxItem[] = [
    { id: '1', name: 'Site Alpha', secondaryKey: 'S101DL', isCurrent: true },
    { id: '2', name: 'Site Beta', secondaryKey: 'S102DL' },
    { id: '3', name: 'Site Gamma', secondaryKey: 'S103DL' },
    { id: '4', name: 'Site Delta', secondaryKey: 'S111DL' },
    { id: '5', name: 'Branch Ops', secondaryKey: 'A543BL' },
  ];
  for (let i = 6; i <= count; i++) {
    items.push({
      id: String(i),
      name: `Extra Project ${String(i)}`,
      secondaryKey: `EXT${String(i)}`,
    });
  }
  return items;
}

interface HarnessProps {
  items: readonly InPlaceComboboxItem[];
  footerActions?: readonly InPlaceComboboxAction[];
  initialTitle?: string;
  onSelectItem?: (item: InPlaceComboboxItem) => void;
  onQueryChange?: (q: string, dirty: boolean) => void;
  onCloseComplete?: (reason: string) => void;
}

function ComboboxHarness({
  items,
  footerActions = [],
  initialTitle = 'Site Alpha',
  onSelectItem = vi.fn(),
  onQueryChange,
  onCloseComplete,
}: HarnessProps) {
  const anchorRef = useRef<HTMLDivElement>(null);
  const listRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);

  const combobox = useInPlaceCombobox({
    items,
    footerActions,
    anchorRef,
    listRef,
    inputRef,
    onSelectItem,
    onQueryChange,
    onCloseComplete,
  });

  return (
    <div>
      <div ref={anchorRef} data-testid="harness-anchor">
        {combobox.isOpen ? (
          <input
            ref={inputRef}
            type="text"
            role="combobox"
            data-testid="harness-input"
            aria-expanded={combobox.isOpen}
            aria-haspopup="listbox"
            aria-autocomplete="list"
            aria-controls={combobox.listboxId}
            aria-activedescendant={combobox.activeOptionId}
            value={combobox.inputValue}
            onChange={(e) => {
              combobox.handleInputChange(e.target.value);
            }}
            onKeyDown={combobox.handleInputKeyDown}
          />
        ) : (
          <span data-testid="harness-static-title">{initialTitle}</span>
        )}
        <button
          ref={triggerRef}
          type="button"
          data-testid="harness-trigger"
          aria-expanded={combobox.isOpen}
          onMouseDown={(e) => {
            if (combobox.isOpen) e.preventDefault();
          }}
          onClick={() => {
            if (combobox.isOpen) {
              combobox.close('toggle', false);
            } else {
              combobox.open(initialTitle, triggerRef.current);
            }
          }}
        >
          ▾
        </button>
        {combobox.isOpen && (
          <InPlaceSwitcherDropdown
            listRef={listRef}
            listboxId={combobox.listboxId}
            ariaLabel="Test switcher"
            testId="harness-listbox"
            options={combobox.options}
            activeIndex={combobox.activeIndex}
            shouldScroll={combobox.shouldScroll}
            query={combobox.inputValue}
            isFilterDirty={combobox.isFilterDirty}
            emptyMessage="No matching projects"
            getItemTestId={(item) => `harness-item-${item.secondaryKey}`}
            onHoverIndex={combobox.setActiveIndex}
            onSelectItem={(item) => {
              combobox.close('select', false);
              onSelectItem(item);
            }}
            onShowMore={combobox.expandAll}
            onSelectAction={(action) => {
              combobox.close('select', false);
              action.onSelect();
            }}
          />
        )}
      </div>
      <button type="button" data-testid="outside-btn">
        Outside
      </button>
    </div>
  );
}

describe('InPlaceSwitcherDropdown & useInPlaceCombobox (KAN-575)', () => {
  const originalInnerHeight = window.innerHeight;
  const originalInnerWidth = window.innerWidth;

  beforeEach(() => {
    vi.restoreAllMocks();
    Object.defineProperty(window, 'innerHeight', { value: 900, configurable: true, writable: true });
    Object.defineProperty(window, 'innerWidth', { value: 1440, configurable: true, writable: true });
  });

  afterEach(() => {
    Object.defineProperty(window, 'innerHeight', {
      value: originalInnerHeight,
      configurable: true,
      writable: true,
    });
    Object.defineProperty(window, 'innerWidth', {
      value: originalInnerWidth,
      configurable: true,
      writable: true,
    });
  });

  it('splitHighlightedMatch slices safely without regex or innerHTML', () => {
    expect(splitHighlightedMatch('Kanban Platform', 'ban', false)).toEqual([
      { text: 'Kanban Platform', isMatch: false },
    ]);
    expect(splitHighlightedMatch('Kanban Platform', '   ', true)).toEqual([
      { text: 'Kanban Platform', isMatch: false },
    ]);
    expect(splitHighlightedMatch('S101DL', 's10', true)).toEqual([
      { text: 'S10', isMatch: true },
      { text: '1DL', isMatch: false },
    ]);
    expect(splitHighlightedMatch('Kanban Platform', 'ban', true)).toEqual([
      { text: 'Kan', isMatch: false },
      { text: 'ban', isMatch: true },
      { text: ' Platform', isMatch: false },
    ]);
    expect(splitHighlightedMatch('Kanban', 'xyz', true)).toEqual([
      { text: 'Kanban', isMatch: false },
    ]);
    // Length-changing Unicode lowercase guard (Turkish capital I with dot)
    expect(splitHighlightedMatch('İstanbul', 'ist', true)).toEqual([
      { text: 'İstanbul', isMatch: false },
    ]);
  });

  it('opens with full pre-selected unfiltered list and filters case-insensitively with <mark>', () => {
    const onSelect = vi.fn();
    const onQueryChange = vi.fn();
    render(
      <ComboboxHarness
        items={buildItems(6)}
        onSelectItem={onSelect}
        onQueryChange={onQueryChange}
        footerActions={[
          { id: 'create', label: 'Create Project', icon: '+', testId: 'harness-create', kind: 'create', onSelect: vi.fn() },
        ]}
      />,
    );

    fireEvent.click(screen.getByTestId('harness-trigger'));
    const input = screen.getByTestId<HTMLInputElement>('harness-input');
    expect(input.value).toBe('Site Alpha');
    expect(document.activeElement).toBe(input);
    expect(input.selectionStart).toBe(0);
    expect(input.selectionEnd).toBe('Site Alpha'.length);

    // Unfiltered initial list shows all 6 items despite prefilled 'Site Alpha'
    expect(screen.getByTestId('harness-item-A543BL')).toBeDefined();
    expect(screen.getByTestId('harness-item-EXT6')).toBeDefined();
    expect(screen.getByTestId('harness-listbox').classList.contains('kb-switcher-listbox--fit')).toBe(true);

    // Filter 'S10' -> S101DL, S102DL, S103DL with <mark>
    fireEvent.change(input, { target: { value: 'S10' } });
    expect(screen.getByTestId('harness-item-S101DL')).toBeDefined();
    expect(screen.getByTestId('harness-item-S102DL')).toBeDefined();
    expect(screen.getByTestId('harness-item-S103DL')).toBeDefined();
    expect(screen.queryByTestId('harness-item-S111DL')).toBeNull();
    expect(screen.queryByTestId('harness-item-A543BL')).toBeNull();
    const marks = screen.getByTestId('harness-listbox').querySelectorAll('mark.kb-switcher-match');
    expect(marks.length).toBeGreaterThanOrEqual(3);
    expect(marks[0]?.textContent).toBe('S10');

    // Filter 'B' -> A543BL
    fireEvent.change(input, { target: { value: 'B' } });
    expect(screen.getByTestId('harness-item-A543BL')).toBeDefined();
    expect(screen.queryByTestId('harness-item-S101DL')).toBeNull();

    // Filter 'L' -> all 5 key-matching items
    fireEvent.change(input, { target: { value: 'L' } });
    expect(screen.getByTestId('harness-item-S101DL')).toBeDefined();
    expect(screen.getByTestId('harness-item-A543BL')).toBeDefined();

    // Empty filter match shows visible presentation message inside listbox & live status outside listbox
    fireEvent.change(input, { target: { value: 'ZZZ_NO_MATCH' } });
    const listboxEl = screen.getByTestId('harness-listbox');
    expect(listboxEl.querySelector('[role="status"]')).toBeNull();
    expect(listboxEl.textContent).toContain('No matching projects');
    expect(screen.getByRole('status').textContent).toBe('No matching projects');
  });

  it('truncates cleanly to viewport fit with Show more, handles ultra-short 360px min-5 fallback, and mobile coarse rows', () => {
    const items = buildItems(30);
    Object.defineProperty(window, 'innerHeight', { value: 450, configurable: true, writable: true });

    const { unmount } = render(
      <ComboboxHarness
        items={items}
        footerActions={[
          { id: 'create', label: 'Create Project', icon: '+', testId: 'harness-create', kind: 'create', onSelect: vi.fn() },
        ]}
      />,
    );

    fireEvent.click(screen.getByTestId('harness-trigger'));
    const listbox = screen.getByTestId('harness-listbox');
    expect(listbox.classList.contains('kb-switcher-listbox--fit')).toBe(true);
    const showMore = screen.getByTestId('harness-listbox-show-more-option');
    expect(showMore.textContent).toMatch(/Show more \(\d+ more\)\.\.\./);
    expect(screen.queryByTestId('harness-item-EXT30')).toBeNull();

    // Expand via Enter on Show more option
    const input = screen.getByTestId('harness-input');
    const options = Array.from(listbox.querySelectorAll('[role="option"]'));
    const showMoreIdx = options.indexOf(showMore);
    for (let i = 0; i < showMoreIdx; i++) {
      fireEvent.keyDown(input, { key: 'ArrowDown' });
    }
    expect(input.getAttribute('aria-activedescendant')).toBe(showMore.id);
    fireEvent.keyDown(input, { key: 'Enter' });

    expect(screen.getByTestId('harness-item-EXT30')).toBeDefined();
    expect(listbox.classList.contains('kb-switcher-listbox--scroll')).toBe(true);
    unmount();

    // Ultra-short 1440x360 viewport with anchor bottom=56 and list top=0 -> exercises anchorRect fallback
    Object.defineProperty(window, 'innerHeight', { value: 360, configurable: true, writable: true });
    vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(function (this: HTMLElement) {
      if (this.dataset.testid === 'harness-anchor') {
        return { top: 100, bottom: 140, left: 0, right: 240, width: 240, height: 40, x: 0, y: 100, toJSON: () => ({}) };
      }
      return { top: 0, bottom: 0, left: 0, right: 240, width: 240, height: 0, x: 0, y: 0, toJSON: () => ({}) };
    });
    const { unmount: unmountShort } = render(
      <ComboboxHarness
        items={items}
        footerActions={[
          { id: 'create', label: 'Create Project', icon: '+', testId: 'harness-create', kind: 'create', onSelect: vi.fn() },
        ]}
      />,
    );
    fireEvent.click(screen.getByTestId('harness-trigger'));
    const shortListbox = screen.getByTestId('harness-listbox');
    expect(shortListbox.classList.contains('kb-switcher-listbox--scroll')).toBe(true);
    const entityOptions = shortListbox.querySelectorAll('[data-testid^="harness-item-"]');
    expect(entityOptions.length).toBeGreaterThanOrEqual(4);
    expect(shortListbox.style.getPropertyValue('--kb-switcher-max-h')).toMatch(/^\d+px$/);
    unmountShort();

    // Mobile 390x844 coarse pointer
    Object.defineProperty(window, 'innerWidth', { value: 390, configurable: true, writable: true });
    Object.defineProperty(window, 'innerHeight', { value: 844, configurable: true, writable: true });
    render(<ComboboxHarness items={items} />);
    fireEvent.click(screen.getByTestId('harness-trigger'));
    expect(screen.getByTestId('harness-listbox-show-more-option')).toBeDefined();
  });

  it('handles ArrowUp/ArrowDown wrap, hover, action select, IME guard, toggle close, and Escape focus restore', () => {
    const onSelect = vi.fn();
    const onAction = vi.fn();
    const onCloseComplete = vi.fn();

    render(
      <ComboboxHarness
        items={buildItems(2).slice(0, 2)}
        onSelectItem={onSelect}
        onCloseComplete={onCloseComplete}
        footerActions={[
          { id: 'settings', label: 'Settings', icon: '⚙️', testId: 'harness-settings', onSelect: onAction },
        ]}
      />,
    );

    const trigger = screen.getByTestId('harness-trigger');
    fireEvent.click(trigger);
    const input = screen.getByTestId('harness-input');
    const opt0 = screen.getByTestId('harness-item-S101DL');
    const opt1 = screen.getByTestId('harness-item-S102DL');
    const actionOpt = screen.getByTestId('harness-settings');

    // ArrowUp wraps to footer action, ArrowDown wraps back to 0
    fireEvent.keyDown(input, { key: 'ArrowUp' });
    expect(input.getAttribute('aria-activedescendant')).toBe(actionOpt.id);
    fireEvent.keyDown(input, { key: 'ArrowDown' });
    expect(input.getAttribute('aria-activedescendant')).toBe(opt0.id);

    // Mouse hover updates activeIndex
    fireEvent.mouseEnter(opt1);
    expect(input.getAttribute('aria-activedescendant')).toBe(opt1.id);

    // IME composition keydown is ignored
    const imeEv = new KeyboardEvent('keydown', { key: 'Enter', bubbles: true });
    Object.defineProperty(imeEv, 'isComposing', { value: true });
    act(() => {
      input.dispatchEvent(imeEv);
    });
    expect(onSelect).not.toHaveBeenCalled();

    // Enter selects highlighted item
    fireEvent.keyDown(input, { key: 'Enter' });
    expect(onSelect).toHaveBeenCalledWith(expect.objectContaining({ secondaryKey: 'S102DL' }));
    expect(screen.queryByTestId('harness-listbox')).toBeNull();

    // Reopen and press Enter on action
    fireEvent.click(trigger);
    const input2 = screen.getByTestId('harness-input');
    fireEvent.keyDown(input2, { key: 'ArrowUp' });
    fireEvent.keyDown(input2, { key: 'Enter' });
    expect(onAction).toHaveBeenCalledTimes(1);

    // Reopen and toggle closed via trigger click
    fireEvent.click(trigger);
    expect(screen.getByTestId('harness-listbox')).toBeDefined();
    fireEvent.mouseDown(trigger);
    fireEvent.click(trigger);
    expect(screen.queryByTestId('harness-listbox')).toBeNull();

    // Reopen and Escape restores focus to trigger
    fireEvent.click(trigger);
    fireEvent.keyDown(screen.getByTestId('harness-input'), { key: 'Escape' });
    expect(document.activeElement).toBe(trigger);
    expect(onCloseComplete).toHaveBeenLastCalledWith('escape');
  });

  it('covers mouseDown/mouseEnter/click on Show more and actions, scrollIntoView on Arrow nav, and empty options guards', async () => {
    const items = buildItems(30);
    const onAction = vi.fn();
    Object.defineProperty(window, 'innerHeight', { value: 450, configurable: true, writable: true });

    const scrollSpy = vi.fn();
    HTMLElement.prototype.scrollIntoView = scrollSpy;

    const { unmount } = render(
      <ComboboxHarness
        items={items}
        footerActions={[
          { id: 'create', label: 'Create Project', icon: '+', testId: 'harness-create', kind: 'create', onSelect: onAction },
        ]}
      />,
    );

    fireEvent.click(screen.getByTestId('harness-trigger'));
    await act(async () => {
      await new Promise((r) => setTimeout(r, 25));
    });

    const listbox = screen.getByTestId('harness-listbox');
    const input = screen.getByTestId('harness-input');
    const showMore = screen.getByTestId('harness-listbox-show-more-option');
    const createOpt = screen.getByTestId('harness-create');

    fireEvent.mouseDown(listbox);
    fireEvent.mouseDown(screen.getByTestId('harness-item-S101DL'));
    fireEvent.mouseDown(showMore);
    fireEvent.mouseEnter(showMore);
    fireEvent.mouseDown(createOpt);
    fireEvent.mouseEnter(createOpt);

    // Keyboard nav triggers scrollIntoView
    fireEvent.keyDown(input, { key: 'ArrowDown' });
    expect(scrollSpy).toHaveBeenCalled();

    // Blur focus away from input before clicking Show more so expandAll refocuses input
    screen.getByTestId('outside-btn').focus();
    fireEvent.click(showMore);
    expect(screen.getByTestId('harness-item-EXT30')).toBeDefined();
    expect(document.activeElement).toBe(input);

    // Clicking footer action closes and triggers callback
    fireEvent.click(screen.getByTestId('harness-create'));
    expect(onAction).toHaveBeenCalledTimes(1);
    unmount();

    // Empty options list guards ArrowDown/ArrowUp/Enter safely
    render(<ComboboxHarness items={[]} initialTitle="None" />);
    fireEvent.click(screen.getByTestId('harness-trigger'));
    const emptyInput = screen.getByTestId('harness-input');
    fireEvent.keyDown(emptyInput, { key: 'ArrowDown' });
    fireEvent.keyDown(emptyInput, { key: 'ArrowUp' });
    fireEvent.keyDown(emptyInput, { key: 'Enter' });
    expect(screen.getByRole('status').textContent).toBe('No matching projects');
  });

  it('switcherApi fetches autocomplete, falls back gracefully to /api/v1/projects, and handles workspaces', async () => {
    const fetchSpy = vi.spyOn(window, 'fetch');

    // 1. Autocomplete happy path with has_more
    fetchSpy.mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          items: [{ id: 'p1', identifier: 'S101DL', name: 'Site 101', icon_type: 'letters' }],
          has_more: true,
          total_count: 600,
        }),
        { status: 200 },
      ),
    );
    const res1 = await fetchProjectsForSwitcher({ limit: 500 });
    expect(res1.hasMore).toBe(true);
    expect(res1.totalCount).toBe(600);
    expect(res1.items[0]?.identifier).toBe('S101DL');

    // 2. Autocomplete array envelope
    fetchSpy.mockResolvedValueOnce(
      new Response(JSON.stringify([{ key: 'ARR', name: 'Array Proj' }]), { status: 200 }),
    );
    const resArr = await fetchProjectsForSwitcher({ q: 'ARR', limit: 500 });
    expect(resArr.items[0]?.key).toBe('ARR');

    // 3. Autocomplete 404 falls back to /api/v1/projects
    fetchSpy
      .mockResolvedValueOnce(new Response('Not found', { status: 404 }))
      .mockResolvedValueOnce(
        new Response(JSON.stringify([{ identifier: 'FB', name: 'Fallback Proj' }]), { status: 200 }),
      );
    const resFallback = await fetchProjectsForSwitcher();
    expect(resFallback.items[0]?.identifier).toBe('FB');
    expect(resFallback.hasMore).toBe(false);

    // 4. Autocomplete throws non-abort error + fallback fails
    fetchSpy
      .mockRejectedValueOnce(new Error('network'))
      .mockResolvedValueOnce(new Response('err', { status: 500 }));
    const resErr = await fetchProjectsForSwitcher();
    expect(resErr.items).toEqual([]);

    // 5. Query with non-ok autocomplete returns empty without calling /api/v1/projects
    fetchSpy.mockResolvedValueOnce(new Response('err', { status: 500 }));
    const resQueryErr = await fetchProjectsForSwitcher({ q: 'S10' });
    expect(resQueryErr.items).toEqual([]);

    // 6. AbortError propagates cleanly
    const abortErr = new DOMException('Aborted', 'AbortError');
    fetchSpy.mockRejectedValueOnce(abortErr);
    await expect(fetchProjectsForSwitcher({ q: 'x' })).rejects.toThrow('Aborted');

    // 7. Workspaces array, envelope, error, and abort
    fetchSpy.mockResolvedValueOnce(
      new Response(JSON.stringify([{ id: 'w1', name: 'General', slug: 'general', is_current: true }]), { status: 200 }),
    );
    expect((await fetchWorkspacesForSwitcher())[0]?.name).toBe('General');

    fetchSpy.mockResolvedValueOnce(
      new Response(JSON.stringify({ items: [{ id: 'w2', name: 'Beta', slug: 'beta' }] }), { status: 200 }),
    );
    expect((await fetchWorkspacesForSwitcher({ q: 'Be' }))[0]?.name).toBe('Beta');

    fetchSpy.mockResolvedValueOnce(new Response('err', { status: 500 }));
    expect(await fetchWorkspacesForSwitcher()).toEqual([]);

    fetchSpy.mockRejectedValueOnce(abortErr);
    await expect(fetchWorkspacesForSwitcher({ q: 'x' })).rejects.toThrow('Aborted');
  });

  it('KAN-861: decouples avatarIdentifier from secondaryKey and sets title attributes for long 50-char slugs', () => {
    const longSlug = 'daybreak-security-test-20261217-long-slug-01234567';
    expect(longSlug.length).toBeGreaterThanOrEqual(50);

    const items: InPlaceComboboxItem[] = [
      {
        id: 'ws-daybreak',
        name: 'Daybreak Security Test',
        secondaryKey: longSlug,
        avatarIdentifier: undefined,
        isCurrent: true,
        iconType: 'letters',
      },
      {
        id: 'proj-kan',
        name: 'ThumbsUp Kanban',
        secondaryKey: 'KAN',
        avatarIdentifier: 'KAN',
        iconType: 'letters',
      },
      {
        id: 'ws-emoji',
        name: 'Rocket Labs',
        secondaryKey: 'rocket-labs-slug',
        iconType: 'emoji',
        iconEmoji: '🚀',
      },
    ];

    render(<ComboboxHarness items={items} initialTitle="Daybreak Security Test" />);
    fireEvent.click(screen.getByTestId('harness-trigger'));

    const wsOpt = screen.getByTestId(`harness-item-${longSlug}`);
    const wsAvatar = wsOpt.querySelector('[data-testid="entity-avatar"]');
    expect(wsAvatar).not.toBeNull();
    // Workspace option derives DS from name, never DA from secondaryKey
    expect(wsAvatar?.textContent).toBe('DS');

    const nameSpan = wsOpt.querySelector('.kb-switcher-option-name');
    const keySpan = wsOpt.querySelector('.kb-switcher-option-key');
    const checkSpan = wsOpt.querySelector('.kb-switcher-option-check');
    expect(nameSpan?.getAttribute('title')).toBe('Daybreak Security Test');
    expect(keySpan?.getAttribute('title')).toBe(longSlug);
    expect(checkSpan?.textContent).toBe('✓');
    // Zero inline style attributes (strict CSP style-src 'self')
    expect(wsOpt.getAttribute('style')).toBeNull();
    expect(nameSpan?.getAttribute('style')).toBeNull();
    expect(keySpan?.getAttribute('style')).toBeNull();

    // Project option uses explicit avatarIdentifier ('KAN' -> 'KA', not 'TK' from 'ThumbsUp Kanban')
    const projOpt = screen.getByTestId('harness-item-KAN');
    const projAvatar = projOpt.querySelector('[data-testid="entity-avatar"]');
    expect(projAvatar?.textContent).toBe('KA');

    // Emoji option keeps emoji icon mode
    const emojiOpt = screen.getByTestId('harness-item-rocket-labs-slug');
    const emojiAvatar = emojiOpt.querySelector('[data-testid="entity-avatar"]');
    expect(emojiAvatar?.getAttribute('data-icon-mode')).toBe('emoji');
    expect(emojiAvatar?.textContent).toBe('🚀');
  });

  it('KAN-849 / KAN-861: supports S1082 Enter and Space keyboard handlers on entity, show-more, and action options', () => {
    const onSelectItem = vi.fn();
    const onAction = vi.fn();
    Object.defineProperty(window, 'innerHeight', { value: 450, configurable: true, writable: true });

    render(
      <ComboboxHarness
        items={buildItems(30)}
        onSelectItem={onSelectItem}
        footerActions={[
          { id: 'create', label: 'Create Project', icon: '+', testId: 'harness-create', kind: 'create', onSelect: onAction },
        ]}
      />,
    );

    fireEvent.click(screen.getByTestId('harness-trigger'));
    const showMore = screen.getByTestId('harness-listbox-show-more-option');
    fireEvent.keyDown(showMore, { key: 'Escape' });
    fireEvent.keyDown(showMore, { key: ' ' });
    expect(screen.getByTestId('harness-item-EXT30')).toBeDefined();

    const opt = screen.getByTestId('harness-item-S102DL');
    fireEvent.keyDown(opt, { key: 'Escape' });
    fireEvent.keyDown(opt, { key: 'Enter' });
    expect(onSelectItem).toHaveBeenCalledWith(expect.objectContaining({ secondaryKey: 'S102DL' }));

    fireEvent.click(screen.getByTestId('harness-trigger'));
    const actionOpt = screen.getByTestId('harness-create');
    fireEvent.keyDown(actionOpt, { key: 'Escape' });
    fireEvent.keyDown(actionOpt, { key: ' ' });
    expect(onAction).toHaveBeenCalledTimes(1);
  });
});
