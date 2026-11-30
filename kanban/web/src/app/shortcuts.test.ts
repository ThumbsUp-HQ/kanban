import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import {
  registerShortcut,
  isEditableElement,
  matchesCombo,
  isApplePlatform,
  getModKeyLabel,
} from './shortcuts';

describe('shortcuts', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  afterEach(() => {
    document.body.innerHTML = '';
  });

  it('identifies editable elements correctly', () => {
    expect(isEditableElement(null)).toBe(false);

    const div = document.createElement('div');
    expect(isEditableElement(div)).toBe(false);

    const input = document.createElement('input');
    expect(isEditableElement(input)).toBe(true);

    const textarea = document.createElement('textarea');
    expect(isEditableElement(textarea)).toBe(true);

    const select = document.createElement('select');
    expect(isEditableElement(select)).toBe(true);

    div.contentEditable = 'true';
    expect(isEditableElement(div)).toBe(true);

    const divAttr = document.createElement('div');
    divAttr.setAttribute('contenteditable', 'true');
    expect(isEditableElement(divAttr)).toBe(true);

    const pmContainer = document.createElement('div');
    pmContainer.className = 'ProseMirror';
    const p = document.createElement('p');
    pmContainer.appendChild(p);
    document.body.appendChild(pmContainer);
    expect(isEditableElement(p)).toBe(true);

    const notAnEl = {} as Element;
    expect(isEditableElement(notAnEl)).toBe(false);
  });

  it('matches keyboard combos correctly for Mod and modifiers', () => {
    const isMac = /Mac|iPhone|iPad|iPod/i.test(navigator.userAgent);

    const eventModK = new KeyboardEvent('keydown', {
      key: 'k',
      metaKey: isMac,
      ctrlKey: !isMac,
    });
    expect(matchesCombo(eventModK, 'Mod+K')).toBe(true);
    expect(matchesCombo(eventModK, 'Cmd/Ctrl+K')).toBe(true);

    const eventPlainK = new KeyboardEvent('keydown', { key: 'k' });
    expect(matchesCombo(eventPlainK, 'Mod+K')).toBe(false);

    const eventBracket = new KeyboardEvent('keydown', { key: '[' });
    expect(matchesCombo(eventBracket, '[')).toBe(true);
    expect(matchesCombo(eventBracket, ']')).toBe(false);

    const eventCtrlA = new KeyboardEvent('keydown', { key: 'a', ctrlKey: true });
    expect(matchesCombo(eventCtrlA, 'ctrl+a')).toBe(true);
    expect(matchesCombo(eventPlainK, 'ctrl+a')).toBe(false);

    const eventMetaA = new KeyboardEvent('keydown', { key: 'a', metaKey: true });
    expect(matchesCombo(eventMetaA, 'meta+a')).toBe(true);
    expect(matchesCombo(eventPlainK, 'meta+a')).toBe(false);

    const eventShiftA = new KeyboardEvent('keydown', { key: 'a', shiftKey: true });
    expect(matchesCombo(eventShiftA, 'shift+a')).toBe(true);
    expect(matchesCombo(eventPlainK, 'shift+a')).toBe(false);

    const eventAltA = new KeyboardEvent('keydown', { key: 'a', altKey: true });
    expect(matchesCombo(eventAltA, 'alt+a')).toBe(true);
    expect(matchesCombo(eventPlainK, 'alt+a')).toBe(false);
  });

  it('registers and triggers shortcut, ignoring editable elements by default', () => {
    const handler = vi.fn();
    const unregister = registerShortcut('[', handler);

    // Trigger on body
    window.dispatchEvent(new KeyboardEvent('keydown', { key: '[' }));
    expect(handler).toHaveBeenCalledTimes(1);

    // Trigger while inside an input
    const input = document.createElement('input');
    document.body.appendChild(input);
    input.focus();

    window.dispatchEvent(new KeyboardEvent('keydown', { key: '[' }));
    // Should NOT have fired second time
    expect(handler).toHaveBeenCalledTimes(1);

    unregister();
    window.dispatchEvent(new KeyboardEvent('keydown', { key: '[' }));
    expect(handler).toHaveBeenCalledTimes(1);
  });

  it('allows shortcuts inside inputs when allowInInputs is true', () => {
    const handler = vi.fn();
    const isMac = /Mac|iPhone|iPad|iPod/i.test(navigator.userAgent);
    const unregister = registerShortcut('Mod+K', handler, { allowInInputs: true });

    const input = document.createElement('input');
    document.body.appendChild(input);
    input.focus();

    window.dispatchEvent(
      new KeyboardEvent('keydown', {
        key: 'k',
        metaKey: isMac,
        ctrlKey: !isMac,
      }),
    );
    expect(handler).toHaveBeenCalledTimes(1);

    unregister();
  });

  it('handles Alt modifier and multiple registered shortcuts with teardown', () => {
    const handler1 = vi.fn();
    const handler2 = vi.fn();

    const unreg1 = registerShortcut('Alt+X', handler1);
    const unreg2 = registerShortcut('Alt+Y', handler2);

    window.dispatchEvent(
      new KeyboardEvent('keydown', { key: 'x', altKey: true }),
    );
    expect(handler1).toHaveBeenCalledTimes(1);
    expect(handler2).not.toHaveBeenCalled();

    window.dispatchEvent(
      new KeyboardEvent('keydown', { key: 'y', altKey: true }),
    );
    expect(handler2).toHaveBeenCalledTimes(1);

    unreg1();
    unreg2();

    // After unregistering all, listener should be torn down
    window.dispatchEvent(
      new KeyboardEvent('keydown', { key: 'x', altKey: true }),
    );
    expect(handler1).toHaveBeenCalledTimes(1);
  });

  it('ignores events when isComposing is true', () => {
    const handler = vi.fn();
    const unregister = registerShortcut('[', handler);

    const event = new KeyboardEvent('keydown', { key: '[' });
    Object.defineProperty(event, 'isComposing', { value: true });

    window.dispatchEvent(event);
    expect(handler).not.toHaveBeenCalled();

    unregister();
  });

  it('handles Alt modifier and multiple registered shortcuts with teardown', () => {
    const handler1 = vi.fn();
    const handler2 = vi.fn();

    const unreg1 = registerShortcut('Alt+X', handler1);
    const unreg2 = registerShortcut('Alt+Y', handler2);

    window.dispatchEvent(
      new KeyboardEvent('keydown', { key: 'x', altKey: true }),
    );
    expect(handler1).toHaveBeenCalledTimes(1);
    expect(handler2).not.toHaveBeenCalled();

    window.dispatchEvent(
      new KeyboardEvent('keydown', { key: 'y', altKey: true }),
    );
    expect(handler2).toHaveBeenCalledTimes(1);

    unreg1();
    unreg2();

    // After unregistering all, listener should be torn down
    window.dispatchEvent(
      new KeyboardEvent('keydown', { key: 'x', altKey: true }),
    );
    expect(handler1).toHaveBeenCalledTimes(1);
  });

  it('KAN-14: guards against event.key === undefined, empty string, or non-string without crashing', () => {
    const syntheticEventUndefined = new KeyboardEvent('keydown');
    Object.defineProperty(syntheticEventUndefined, 'key', { value: undefined });
    expect(matchesCombo(syntheticEventUndefined, 'Mod+K')).toBe(false);

    const syntheticEventEmpty = new KeyboardEvent('keydown');
    Object.defineProperty(syntheticEventEmpty, 'key', { value: '' });
    expect(matchesCombo(syntheticEventEmpty, 'Mod+K')).toBe(false);

    const syntheticEventNumber = new KeyboardEvent('keydown');
    Object.defineProperty(syntheticEventNumber, 'key', { value: 123 });
    expect(matchesCombo(syntheticEventNumber, 'Mod+K')).toBe(false);
  });

  it('KAN-14: handles synthetic autofill keydown event with undefined key without throwing in global listener', () => {
    const handler = vi.fn();
    const unregister = registerShortcut('Mod+K', handler, { allowInInputs: true });

    const inputEmail = document.createElement('input');
    inputEmail.type = 'email';
    document.body.appendChild(inputEmail);
    inputEmail.focus();

    const autofillEvent = new KeyboardEvent('keydown', { bubbles: true });
    Object.defineProperty(autofillEvent, 'key', { value: undefined });

    expect(() => {
      window.dispatchEvent(autofillEvent);
    }).not.toThrow();

    expect(handler).not.toHaveBeenCalled();

    unregister();
  });

  it('KAN-14: tests Mod key branches across Mac and non-Mac user agents', () => {
    const originalUserAgent = navigator.userAgent;
    try {
      Object.defineProperty(navigator, 'userAgent', {
        value: 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)',
        configurable: true,
      });

      const macMetaEvent = new KeyboardEvent('keydown', { key: 'k', metaKey: true });
      expect(matchesCombo(macMetaEvent, 'Mod+K')).toBe(true);

      const macCtrlEvent = new KeyboardEvent('keydown', { key: 'k', ctrlKey: true });
      expect(matchesCombo(macCtrlEvent, 'Mod+K')).toBe(false);
    } finally {
      Object.defineProperty(navigator, 'userAgent', {
        value: originalUserAgent,
        configurable: true,
      });
    }
  });

  it('KAN-570: isApplePlatform and getModKeyLabel detect Apple vs Linux/Windows/ChromeOS/Android/SSR accurately', () => {
    // Apple platforms
    expect(isApplePlatform({ userAgentData: { platform: 'macOS' } })).toBe(true);
    expect(getModKeyLabel({ userAgentData: { platform: 'macOS' } })).toBe('Cmd+K');
    expect(isApplePlatform({ platform: 'MacIntel' })).toBe(true);
    expect(getModKeyLabel({ platform: 'MacIntel' })).toBe('Cmd+K');
    expect(isApplePlatform({ userAgent: 'Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X)' })).toBe(true);
    expect(getModKeyLabel({ platform: 'iPad' })).toBe('Cmd+K');
    expect(getModKeyLabel({ platform: 'iPod' })).toBe('Cmd+K');

    // Non-Apple platforms (Linux, Windows, ChromeOS, Android)
    expect(isApplePlatform({ userAgentData: { platform: 'Linux' }, platform: 'Linux x86_64' })).toBe(false);
    expect(getModKeyLabel({ userAgentData: { platform: 'Linux' }, platform: 'Linux x86_64' })).toBe('Ctrl+K');
    expect(isApplePlatform({ userAgentData: { platform: 'Windows' }, platform: 'Win32' })).toBe(false);
    expect(getModKeyLabel({ userAgentData: { platform: 'Windows' }, platform: 'Win32' })).toBe('Ctrl+K');
    expect(getModKeyLabel({ userAgentData: { platform: 'Chrome OS' }, userAgent: 'CrOS x86_64' })).toBe('Ctrl+K');
    expect(getModKeyLabel({ userAgentData: { platform: 'Android' }, userAgent: 'Mozilla/5.0 (Linux; Android 14)' })).toBe('Ctrl+K');

    // Empty userAgentData.platform falls back to platform / userAgent
    expect(getModKeyLabel({ userAgentData: { platform: '' }, platform: 'MacIntel' })).toBe('Cmd+K');
    expect(getModKeyLabel({ userAgentData: { platform: '' }, platform: '', userAgent: 'Mozilla/5.0 (X11; Linux x86_64)' })).toBe('Ctrl+K');
    expect(getModKeyLabel({})).toBe('Ctrl+K');

    // SSR / null navigator
    expect(isApplePlatform(null)).toBe(false);
    expect(getModKeyLabel(null)).toBe('Ctrl+K');

    // When navigator is undefined (SSR simulation)
    const origNav = globalThis.navigator;
    try {
      vi.stubGlobal('navigator', undefined);
      expect(isApplePlatform()).toBe(false);
      expect(getModKeyLabel()).toBe('Ctrl+K');
    } finally {
      vi.stubGlobal('navigator', origNav);
    }
  });

  it('KAN-575: rejects unexpected modifiers on Mod, Shift+W/Shift+P, and single-key shortcuts while preserving ?', () => {
    expect(matchesCombo(new KeyboardEvent('keydown', { key: 'W', shiftKey: true }), 'Shift+W')).toBe(true);
    expect(matchesCombo(new KeyboardEvent('keydown', { key: 'P', shiftKey: true }), 'Shift+P')).toBe(true);

    // Ctrl/Cmd/Alt must never trigger Shift+W, Shift+P, or plain W/P/C
    expect(matchesCombo(new KeyboardEvent('keydown', { key: 'w', ctrlKey: true }), 'Shift+W')).toBe(false);
    expect(matchesCombo(new KeyboardEvent('keydown', { key: 'W', ctrlKey: true, shiftKey: true }), 'Shift+W')).toBe(false);
    expect(matchesCombo(new KeyboardEvent('keydown', { key: 'w', metaKey: true }), 'Shift+W')).toBe(false);
    expect(matchesCombo(new KeyboardEvent('keydown', { key: 'w', altKey: true }), 'Shift+W')).toBe(false);
    expect(matchesCombo(new KeyboardEvent('keydown', { key: 'p', ctrlKey: true }), 'Shift+P')).toBe(false);
    expect(matchesCombo(new KeyboardEvent('keydown', { key: 'P', metaKey: true, shiftKey: true }), 'Shift+P')).toBe(false);
    expect(matchesCombo(new KeyboardEvent('keydown', { key: 'p', altKey: true }), 'Shift+P')).toBe(false);

    // Shift+C / Shift+P must not misfire plain 'C' / 'P'
    expect(matchesCombo(new KeyboardEvent('keydown', { key: 'C', shiftKey: true }), 'C')).toBe(false);
    expect(matchesCombo(new KeyboardEvent('keydown', { key: 'c' }), 'C')).toBe(true);
    expect(matchesCombo(new KeyboardEvent('keydown', { key: 'P', shiftKey: true }), 'p')).toBe(false);

    // Mod+K rejects unexpected Shift/Alt or simultaneous Ctrl+Meta
    const isMac = /Mac|iPhone|iPad|iPod/i.test(navigator.userAgent);
    expect(
      matchesCombo(
        new KeyboardEvent('keydown', { key: 'K', metaKey: isMac, ctrlKey: !isMac, shiftKey: true }),
        'Mod+K',
      ),
    ).toBe(false);
    expect(
      matchesCombo(
        new KeyboardEvent('keydown', { key: 'k', metaKey: true, ctrlKey: true }),
        'Mod+K',
      ),
    ).toBe(false);

    // '?' produced via Shift+/ still matches '?'
    expect(matchesCombo(new KeyboardEvent('keydown', { key: '?', shiftKey: true }), '?')).toBe(true);
  });
});
