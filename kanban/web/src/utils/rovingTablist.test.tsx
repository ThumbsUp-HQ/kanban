// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import { describe, it, expect } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import React, { useState } from 'react';
import { handleRovingTablistKeyDown } from './rovingTablist';

function DemoTablist() {
  const [active, setActive] = useState<'a' | 'b' | 'c'>('a');
  return (
    <div role="tablist" onKeyDown={handleRovingTablistKeyDown}>
      <button
        type="button"
        role="tab"
        aria-selected={active === 'a'}
        tabIndex={active === 'a' ? 0 : -1}
        onClick={() => { setActive('a'); }}
      >
        Alpha
      </button>
      <button
        type="button"
        role="tab"
        aria-selected={active === 'b'}
        tabIndex={active === 'b' ? 0 : -1}
        onClick={() => { setActive('b'); }}
      >
        Beta
      </button>
      <button
        type="button"
        role="tab"
        aria-selected={active === 'c'}
        tabIndex={active === 'c' ? 0 : -1}
        onClick={() => { setActive('c'); }}
      >
        Gamma
      </button>
    </div>
  );
}

describe('handleRovingTablistKeyDown (KAN-560)', () => {
  it('supports ArrowRight, ArrowLeft, Home, End wrapping and ignores non-navigation keys', () => {
    render(<DemoTablist />);
    const alpha = screen.getByRole('tab', { name: 'Alpha' });
    const beta = screen.getByRole('tab', { name: 'Beta' });
    const gamma = screen.getByRole('tab', { name: 'Gamma' });

    alpha.focus();
    fireEvent.keyDown(alpha, { key: 'Enter' });
    expect(alpha.getAttribute('tabindex')).toBe('0');

    fireEvent.keyDown(alpha, { key: 'ArrowRight' });
    expect(document.activeElement).toBe(beta);
    expect(beta.getAttribute('tabindex')).toBe('0');
    expect(alpha.getAttribute('tabindex')).toBe('-1');

    fireEvent.keyDown(beta, { key: 'End' });
    expect(document.activeElement).toBe(gamma);

    fireEvent.keyDown(gamma, { key: 'ArrowRight' });
    expect(document.activeElement).toBe(alpha);

    fireEvent.keyDown(alpha, { key: 'ArrowLeft' });
    expect(document.activeElement).toBe(gamma);

    fireEvent.keyDown(gamma, { key: 'Home' });
    expect(document.activeElement).toBe(alpha);
  });

  it('handles empty tablists cleanly', () => {
    const { container } = render(<div role="tablist" onKeyDown={handleRovingTablistKeyDown} />);
    const tablist = container.querySelector<HTMLElement>('[role="tablist"]');
    if (!tablist) throw new Error('tablist not found');
    fireEvent.keyDown(tablist, { key: 'ArrowRight' });
    expect(tablist).toBeDefined();
  });
});
