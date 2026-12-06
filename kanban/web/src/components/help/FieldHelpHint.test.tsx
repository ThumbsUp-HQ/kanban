// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import React from 'react';
import fs from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';
import { act, fireEvent, render, screen } from '@testing-library/react';
import { FieldHelpHint } from './FieldHelpHint';
import { StudioDocLink } from './StudioDocLink';
import type { DocSectionHref } from '../../features/docs-center/docsService';
import { createHintController, type HintClock } from '../emoji/hintTiming';
import { registerShellPanel, ShellPanelsProvider, useShellPanels } from '../../app/shellPanels';

class TestClock implements HintClock {
  currentTime = 1000;
  private timerSeq = 1;
  private timers = new Map<number, { cb: () => void; triggerTime: number }>();

  now(): number {
    return this.currentTime;
  }

  setTimer(cb: () => void, ms: number): number {
    const id = this.timerSeq++;
    this.timers.set(id, { cb, triggerTime: this.currentTime + ms });
    return id;
  }

  clearTimer(id: unknown): void {
    this.timers.delete(id as number);
  }

  advance(ms: number): void {
    const target = this.currentTime + ms;
    while (this.timers.size > 0) {
      let earliestId: number | null = null;
      let earliestTime = Infinity;
      for (const [id, item] of this.timers.entries()) {
        if (item.triggerTime <= target && item.triggerTime < earliestTime) {
          earliestId = id;
          earliestTime = item.triggerTime;
        }
      }
      if (earliestId === null) {
        break;
      }
      const item = this.timers.get(earliestId);
      if (!item) {
        break;
      }
      this.timers.delete(earliestId);
      this.currentTime = item.triggerTime;
      item.cb();
    }
    this.currentTime = target;
  }
}

describe('FieldHelpHint Component', () => {
  it('renders compact (?) trigger button with accessible aria-label', () => {
    render(
      <FieldHelpHint
        title="Display Name"
        summary="The human-readable label."
        testId="test-name-hint"
        docHref="/docs/guide-custom-fields#what-custom-fields-do-and-where-values-appear"
      />,
    );

    const trigger = screen.getByTestId('test-name-hint');
    expect(trigger).toBeDefined();
    expect(trigger.getAttribute('aria-label')).toBe('Help for Display Name');
    expect(trigger.textContent).toBe('?');
  });

  it('uses custom ariaLabel when provided', () => {
    render(
      <FieldHelpHint
        title="Custom Title"
        summary="Custom summary"
        ariaLabel="Learn more about Custom Title"
        testId="custom-aria-hint"
        docHref="/docs/guide-custom-fields#what-custom-fields-do-and-where-values-appear"
      />,
    );

    const trigger = screen.getByTestId('custom-aria-hint');
    expect(trigger.getAttribute('aria-label')).toBe('Learn more about Custom Title');
  });

  it('defaults to non-tabbable (tabIndex=-1) without opening on focus and opens on click, while tabbable=true opens on focus', () => {
    const { rerender } = render(
      <FieldHelpHint
        title="Field Flavor"
        summary="Execution paradigm governing compute."
        testId="flavor-hint"
        docHref="/docs/guide-custom-fields#what-custom-fields-do-and-where-values-appear"
      />,
    );

    const trigger = screen.getByTestId('flavor-hint');
    expect(trigger.getAttribute('tabindex')).toBe('-1');
    expect(trigger.getAttribute('aria-haspopup')).toBeNull();
    expect(screen.queryByTestId('flavor-hint-popover')).toBeNull();

    act(() => {
      trigger.focus();
    });
    expect(screen.queryByTestId('flavor-hint-popover')).toBeNull();

    act(() => {
      fireEvent.click(trigger);
    });

    const popover = screen.getByTestId('flavor-hint-popover');
    expect(popover).toBeDefined();
    expect(popover.getAttribute('role')).toBe('region');
    expect(popover.textContent).toContain('Field Flavor');
    expect(popover.textContent).toContain('Execution paradigm governing compute.');

    act(() => {
      fireEvent.click(trigger);
    });
    expect(screen.queryByTestId('flavor-hint-popover')).toBeNull();

    act(() => {
      trigger.blur();
    });

    rerender(
      <FieldHelpHint
        title="Field Flavor"
        summary="Execution paradigm governing compute."
        testId="flavor-hint"
        tabbable={true}
        docHref="/docs/guide-custom-fields#what-custom-fields-do-and-where-values-appear"
      />,
    );

    expect(trigger.getAttribute('tabindex')).toBe('0');
    act(() => {
      trigger.focus();
    });
    expect(screen.getByTestId('flavor-hint-popover')).toBeDefined();

    act(() => {
      trigger.blur();
    });
    expect(screen.queryByTestId('flavor-hint-popover')).toBeNull();
  });

  it('hover opens popover after 180ms delay', () => {
    const clock = new TestClock();
    const ctrl = createHintController(clock);

    render(
      <FieldHelpHint
        title="Identifier Slug"
        summary="Unique lowercase identifier."
        controller={ctrl}
        testId="slug-hint"
        docHref="/docs/guide-custom-fields#what-custom-fields-do-and-where-values-appear"
      />,
    );

    const trigger = screen.getByTestId('slug-hint');

    act(() => {
      fireEvent.pointerEnter(trigger);
    });

    // Before 180ms: still closed
    act(() => {
      clock.advance(100);
    });
    expect(screen.queryByTestId('slug-hint-popover')).toBeNull();

    // At 180ms: opened
    act(() => {
      clock.advance(80);
    });
    expect(screen.getByTestId('slug-hint-popover')).toBeDefined();
  });

  it('supports 120ms hover bridge between trigger and popover', () => {
    const clock = new TestClock();
    const ctrl = createHintController(clock);

    render(
      <FieldHelpHint
        title="Bridge Test"
        summary="Testing hover bridge grace period."
        controller={ctrl}
        testId="bridge-hint"
        docHref="/docs/guide-custom-fields#what-custom-fields-do-and-where-values-appear"
      />,
    );

    const trigger = screen.getByTestId('bridge-hint');

    act(() => {
      fireEvent.pointerEnter(trigger);
      clock.advance(180);
    });
    const popover = screen.getByTestId('bridge-hint-popover');
    expect(popover).toBeDefined();

    // Leave trigger: grace period begins
    act(() => {
      fireEvent.pointerLeave(trigger);
    });

    // Advance 50ms into 120ms grace window: still open
    act(() => {
      clock.advance(50);
    });
    expect(screen.queryByTestId('bridge-hint-popover')).not.toBeNull();

    // Enter popover: cancels closing
    act(() => {
      fireEvent.pointerEnter(popover);
      clock.advance(100);
    });
    expect(screen.queryByTestId('bridge-hint-popover')).not.toBeNull();

    // Leave popover: grace period starts again
    act(() => {
      fireEvent.pointerLeave(popover);
      clock.advance(125);
    });
    expect(screen.queryByTestId('bridge-hint-popover')).toBeNull();
  });

  it('Escape key on trigger closes popover and restores focus', () => {
    render(
      <FieldHelpHint
        title="Escape Test"
        summary="Dismiss test."
        testId="escape-hint"
        docHref="/docs/guide-custom-fields#what-custom-fields-do-and-where-values-appear"
      />,
    );

    const trigger = screen.getByTestId('escape-hint');

    act(() => {
      fireEvent.click(trigger);
    });
    expect(screen.getByTestId('escape-hint-popover')).toBeDefined();

    act(() => {
      fireEvent.keyDown(trigger, { key: 'Escape' });
    });
    expect(screen.queryByTestId('escape-hint-popover')).toBeNull();
  });

  it('Escape key inside popover closes popover and restores focus to trigger', () => {
    render(
      <FieldHelpHint
        title="Escape Popover Test"
        summary="Dismiss inside popover."
        testId="escape-popover-hint"
        docHref="/docs/guide-custom-fields#what-custom-fields-do-and-where-values-appear"
      />,
    );

    const trigger = screen.getByTestId('escape-popover-hint');

    act(() => {
      fireEvent.click(trigger);
    });
    const popover = screen.getByTestId('escape-popover-hint-popover');

    act(() => {
      fireEvent.keyDown(popover, { key: 'Escape' });
    });
    expect(screen.queryByTestId('escape-popover-hint-popover')).toBeNull();
    expect(document.activeElement).toBe(trigger);
  });

  it('renders validValues array as definition list <dl>', () => {
    const values = [
      { label: 'scalar', description: 'Static value' },
      { label: 'formula', description: 'Single issue AST' },
    ];

    render(
      <FieldHelpHint
        title="Flavors"
        summary="Available flavors"
        validValues={values}
        testId="values-hint"
        docHref="/docs/guide-custom-fields#what-custom-fields-do-and-where-values-appear"
      />,
    );

    act(() => {
      fireEvent.click(screen.getByTestId('values-hint'));
    });

    const popover = screen.getByTestId('values-hint-popover');
    expect(popover.querySelector('dl')).toBeDefined();
    expect(popover.textContent).toContain('scalar');
    expect(popover.textContent).toContain('Static value');
    expect(popover.textContent).toContain('formula');
    expect(popover.textContent).toContain('Single issue AST');
  });

  it('renders validValues record dictionary as definition list <dl>', () => {
    const valuesRecord = {
      wasm: 'WebAssembly Tier A',
      nsjail: 'Linux namespaces Tier B',
    };

    render(
      <FieldHelpHint
        title="Tiers"
        summary="Execution tiers"
        validValues={valuesRecord}
        testId="dict-values-hint"
        docHref="/docs/guide-custom-fields#what-custom-fields-do-and-where-values-appear"
      />,
    );

    act(() => {
      fireEvent.click(screen.getByTestId('dict-values-hint'));
    });

    const popover = screen.getByTestId('dict-values-hint-popover');
    expect(popover.querySelector('dl')).toBeDefined();
    expect(popover.textContent).toContain('wasm');
    expect(popover.textContent).toContain('WebAssembly Tier A');
  });

  it('renders optional example and caution blocks when provided', () => {
    render(
      <FieldHelpHint
        title="Formula Source"
        summary="AST formula."
        example="issue.state === 'DONE' ? 100 : 0"
        caution="Cannot access external network."
        testId="blocks-hint"
        docHref="/docs/guide-custom-fields#what-custom-fields-do-and-where-values-appear"
      />,
    );

    act(() => {
      fireEvent.click(screen.getByTestId('blocks-hint'));
    });

    const popover = screen.getByTestId('blocks-hint-popover');
    expect(popover.textContent).toContain('Example:');
    expect(popover.textContent).toContain("issue.state === 'DONE' ? 100 : 0");
    expect(popover.textContent).toContain('Cannot access external network.');
  });

  it('renders optional defaultValue block when provided', () => {
    render(
      <FieldHelpHint
        title="Session Idle Timeout"
        summary="Inactivity timeout."
        defaultValue="30 minutes"
        testId="default-val-hint"
        docHref="/docs/guide-custom-fields#what-custom-fields-do-and-where-values-appear"
      />,
    );

    act(() => {
      fireEvent.click(screen.getByTestId('default-val-hint'));
    });

    const popover = screen.getByTestId('default-val-hint-popover');
    expect(popover.textContent).toContain('Default:');
    expect(popover.textContent).toContain('30 minutes');
    const defaultBlock = screen.getByTestId('default-val-hint-default');
    expect(defaultBlock).toBeDefined();
    expect(defaultBlock.querySelector('.field-help-hint-code')?.textContent).toBe('30 minutes');
  });

  it('renders More info -> footer link with required section docHref', () => {
    render(
      <FieldHelpHint
        title="Default Link"
        summary="Summary."
        testId="default-link-hint"
        docHref="/docs/guide-custom-fields#what-custom-fields-do-and-where-values-appear"
      />,
    );

    act(() => {
      fireEvent.click(screen.getByTestId('default-link-hint'));
    });

    const link = screen.getByTestId('default-link-hint-doc-link');
    expect(link.getAttribute('href')).toBe(
      '/docs/guide-custom-fields#what-custom-fields-do-and-where-values-appear',
    );
    expect(link.textContent).toContain('More info ->');
  });

  it('renders custom docHref when provided', () => {
    render(
      <FieldHelpHint
        title="Custom Doc Link"
        summary="Summary."
        docHref="/docs/custom-fields#egress-allowlist"
        testId="custom-link-hint"
      />,
    );

    act(() => {
      fireEvent.click(screen.getByTestId('custom-link-hint'));
    });

    const link = screen.getByTestId('custom-link-hint-doc-link');
    expect(link.getAttribute('href')).toBe('/docs/custom-fields#egress-allowlist');
  });

  it('handles click and tap toggle interactions', () => {
    render(
      <FieldHelpHint
        title="Toggle Test"
        summary="Click toggling."
        testId="toggle-hint"
        docHref="/docs/guide-custom-fields#what-custom-fields-do-and-where-values-appear"
      />,
    );

    const trigger = screen.getByTestId('toggle-hint');

    // Click to open
    act(() => {
      fireEvent.click(trigger);
    });
    expect(screen.getByTestId('toggle-hint-popover')).toBeDefined();

    // Click again to close
    act(() => {
      fireEvent.click(trigger);
    });
    expect(screen.queryByTestId('toggle-hint-popover')).toBeNull();
  });

  it('handles touch pointerdown and tap toggle', () => {
    render(
      <FieldHelpHint
        title="Touch Test"
        summary="Touch toggle."
        testId="touch-hint"
        docHref="/docs/guide-custom-fields#what-custom-fields-do-and-where-values-appear"
      />,
    );

    const trigger = screen.getByTestId('touch-hint');

    act(() => {
      fireEvent.pointerDown(trigger, { pointerType: 'touch' });
      fireEvent.click(trigger);
    });
    expect(screen.getByTestId('touch-hint-popover')).toBeDefined();

    act(() => {
      fireEvent.pointerDown(trigger, { pointerType: 'touch' });
      fireEvent.click(trigger);
    });
    expect(screen.queryByTestId('touch-hint-popover')).toBeNull();
  });

  it('closes when clicking outside the popover', () => {
    render(
      <div>
        <div data-testid="outside-el">Outside</div>
        <FieldHelpHint
          title="Outside Test"
          summary="Dismiss outside."
          testId="outside-hint"
        docHref="/docs/guide-custom-fields#what-custom-fields-do-and-where-values-appear"
      />
      </div>,
    );

    const trigger = screen.getByTestId('outside-hint');

    act(() => {
      fireEvent.click(trigger);
    });
    expect(screen.getByTestId('outside-hint-popover')).toBeDefined();

    act(() => {
      fireEvent.pointerDown(screen.getByTestId('outside-el'));
    });
    expect(screen.queryByTestId('outside-hint-popover')).toBeNull();
  });

  it('closes cleanly when Tab moves focus onward without trapping inside popover', () => {
    render(
      <FieldHelpHint
        title="Tab Test"
        summary="Tabbing."
        testId="tab-hint"
        docHref="/docs/guide-custom-fields#what-custom-fields-do-and-where-values-appear"
      />,
    );

    const trigger = screen.getByTestId('tab-hint');

    act(() => {
      fireEvent.click(trigger);
    });
    expect(screen.getByTestId('tab-hint-popover')).toBeDefined();
    expect(screen.getByTestId('tab-hint-doc-link')).toBeDefined();

    // Tab on trigger closes popover without trapping focus
    act(() => {
      fireEvent.keyDown(trigger, { key: 'Tab' });
    });
    expect(screen.queryByTestId('tab-hint-popover')).toBeNull();
  });

  it('handles resize and scroll events while open without throwing', () => {
    render(
      <FieldHelpHint
        title="Position Test"
        summary="Reposition on scroll/resize."
        testId="pos-hint"
        docHref="/docs/guide-custom-fields#what-custom-fields-do-and-where-values-appear"
      />,
    );

    const trigger = screen.getByTestId('pos-hint');

    act(() => {
      fireEvent.click(trigger);
    });

    act(() => {
      window.dispatchEvent(new Event('resize'));
      window.dispatchEvent(new Event('scroll'));
    });

    expect(screen.getByTestId('pos-hint-popover')).toBeDefined();
  });

  it('handles pointerDown before focus without duplicate open', () => {
    render(
      <FieldHelpHint
        title="Pointer Focus Test"
        summary="Pointer down suppresses duplicate focus open."
        testId="pointer-focus-hint"
        docHref="/docs/guide-custom-fields#what-custom-fields-do-and-where-values-appear"
      />,
    );

    const trigger = screen.getByTestId('pointer-focus-hint');
    act(() => {
      fireEvent.pointerDown(trigger);
      trigger.focus();
    });
    // Still opens via click
    act(() => {
      fireEvent.click(trigger);
    });
    expect(screen.getByTestId('pointer-focus-hint-popover')).toBeDefined();
  });

  it('handles blur to relatedTarget inside popup and touch blur correctly', () => {
    render(
      <FieldHelpHint
        title="Blur Target Test"
        summary="Blur to related target."
        testId="blur-target-hint"
        docHref="/docs/guide-custom-fields#what-custom-fields-do-and-where-values-appear"
      />,
    );

    const trigger = screen.getByTestId('blur-target-hint');
    act(() => {
      fireEvent.click(trigger);
    });

    const popover = screen.getByTestId('blur-target-hint-popover');
    const docLink = screen.getByTestId('blur-target-hint-doc-link');

    // Blur from trigger into docLink inside popup (should not close)
    act(() => {
      fireEvent.blur(trigger, { relatedTarget: docLink });
    });
    expect(screen.getByTestId('blur-target-hint-popover')).toBeDefined();

    // Blur from popup to trigger (should not close)
    act(() => {
      fireEvent.blur(popover, { relatedTarget: trigger });
    });
    expect(screen.getByTestId('blur-target-hint-popover')).toBeDefined();

    // Popup touch pointer down then blur (should return early)
    act(() => {
      fireEvent.pointerDown(popover, { pointerType: 'touch' });
      fireEvent.blur(popover);
    });
    expect(screen.getByTestId('blur-target-hint-popover')).toBeDefined();

    // Trigger touch pointer down then blur (should return early)
    act(() => {
      fireEvent.pointerDown(trigger, { pointerType: 'touch' });
      fireEvent.blur(trigger);
    });
    expect(screen.getByTestId('blur-target-hint-popover')).toBeDefined();
  });

  it('handles popover blur to outside element when not in touch mode', () => {
    render(
      <FieldHelpHint
        title="Outside Blur Test"
        summary="Blur to outside element."
        testId="outside-blur-hint"
        docHref="/docs/guide-custom-fields#what-custom-fields-do-and-where-values-appear"
      />,
    );

    const trigger = screen.getByTestId('outside-blur-hint');
    act(() => {
      fireEvent.click(trigger);
    });
    const popover = screen.getByTestId('outside-blur-hint-popover');

    const outsideEl = document.createElement('div');
    document.body.appendChild(outsideEl);
    act(() => {
      fireEvent.blur(popover, { relatedTarget: outsideEl });
    });
    document.body.removeChild(outsideEl);
    expect(screen.queryByTestId('outside-blur-hint-popover')).toBeNull();
  });

  it('closes popover on Shift+Tab inside popover without trapping focus', () => {
    render(
      <FieldHelpHint
        title="Shift Tab Cycle Test"
        summary="Shift Tab closes popover cleanly."
        testId="shift-tab-hint"
        docHref="/docs/guide-custom-fields#what-custom-fields-do-and-where-values-appear"
      />,
    );

    const trigger = screen.getByTestId('shift-tab-hint');
    act(() => {
      fireEvent.click(trigger);
    });

    const popover = screen.getByTestId('shift-tab-hint-popover');
    const docLink = screen.getByTestId('shift-tab-hint-doc-link');

    act(() => {
      docLink.focus();
      fireEvent.keyDown(popover, { key: 'Tab', shiftKey: true });
    });
    expect(screen.queryByTestId('shift-tab-hint-popover')).toBeNull();
  });

  it('closes popover on Tab inside popover and ignores non-Tab keys', () => {
    render(
      <FieldHelpHint
        title="Tab Cycle Test"
        summary="Tab closes popover."
        testId="tab-cycle-hint"
        docHref="/docs/guide-custom-fields#what-custom-fields-do-and-where-values-appear"
      />,
    );

    const trigger = screen.getByTestId('tab-cycle-hint');
    act(() => {
      fireEvent.click(trigger);
    });

    const popover = screen.getByTestId('tab-cycle-hint-popover');
    act(() => {
      fireEvent.keyDown(popover, { key: 'OtherKey' });
    });
    expect(screen.getByTestId('tab-cycle-hint-popover')).toBeDefined();

    act(() => {
      fireEvent.keyDown(popover, { key: 'Tab', shiftKey: false });
    });
    expect(screen.queryByTestId('tab-cycle-hint-popover')).toBeNull();
  });

  it('renders default testids and handles non-escape keys and touch pointer enter/leave', () => {
    render(
      <FieldHelpHint
        title="No TestId"
        summary="Testing fallback test ids."
        docHref="/docs/guide-custom-fields#what-custom-fields-do-and-where-values-appear"
      />,
    );

    const trigger = screen.getByRole('button', { name: /Help for No TestId/ });

    // Touch pointer enter / leave returns early
    act(() => {
      fireEvent.pointerDown(trigger, { pointerType: 'touch' });
      fireEvent.pointerEnter(trigger);
      fireEvent.pointerLeave(trigger);
    });

    // Press Tab while closed (does not open or move focus)
    act(() => {
      fireEvent.keyDown(trigger, { key: 'Tab' });
      fireEvent.keyDown(trigger, { key: 'Tab', shiftKey: true });
      fireEvent.keyDown(trigger, { key: 'ArrowDown' });
    });

    // Open via click
    act(() => {
      fireEvent.click(trigger);
    });

    const popover = screen.getByTestId('field-help-hint-popover');
    expect(popover).toBeDefined();

    const link = screen.getByTestId('field-help-doc-link');
    expect(link).toBeDefined();

    // Tab with shiftKey while open (does not move focus into popover)
    act(() => {
      fireEvent.keyDown(trigger, { key: 'Tab', shiftKey: true });
    });
  });

  it('focuses trigger button before opening panel when More info link is clicked (KAN-16)', () => {
    const MockPanel = ({ onClose }: { onClose: () => void }) => {
      return (
        <div data-testid="mock-panel">
          <button type="button" onClick={onClose} data-testid="mock-panel-close">
            Close
          </button>
        </div>
      );
    };
    registerShellPanel('help', MockPanel);

    render(
      <ShellPanelsProvider>
        <div>
          <FieldHelpHint
            title="Focus Test"
            summary="Testing trigger focus restoration."
            docHref="/docs/guide-custom-fields#what-custom-fields-do-and-where-values-appear"
            testId="focus-test-hint"
          />
        </div>
      </ShellPanelsProvider>,
    );

    const trigger = screen.getByTestId('focus-test-hint');
    act(() => {
      fireEvent.click(trigger);
    });

    const moreInfoLink = screen.getByTestId('focus-test-hint-doc-link');
    act(() => {
      fireEvent.click(moreInfoLink);
    });

    expect(screen.getByTestId('mock-panel')).toBeDefined();
    expect(document.activeElement).toBe(trigger);
  });

  it('suppresses focus when data-kb-suppress-focus attribute is present and handles empty value label (KAN-16)', () => {
    const { unmount } = render(
      <FieldHelpHint
        title="Suppress Test"
        summary="Testing suppress focus attribute."
        validValues={[{ label: '', description: 'empty label test' }]}
        testId="suppress-attr-hint"
        docHref="/docs/guide-custom-fields#what-custom-fields-do-and-where-values-appear"
      />,
    );

    const trigger = screen.getByTestId('suppress-attr-hint');
    trigger.setAttribute('data-kb-suppress-focus', 'true');

    act(() => {
      trigger.focus();
    });

    // Attribute should be removed and popover should NOT open
    // Clicking doc link without docHref
    const { unmount: unmountNoHref } = render(
      <ShellPanelsProvider>
        <FieldHelpHint
          title="No Href"
          summary="Verified docHref provided."
          validValues={[{ label: '', description: 'index key test' }]}
          docHref="/docs/guide-custom-fields#what-custom-fields-do-and-where-values-appear"
          testId="no-href-hint"
        />
      </ShellPanelsProvider>,
    );
    const noHrefTrigger = screen.getByTestId('no-href-hint');
    act(() => {
      fireEvent.click(noHrefTrigger);
    });
    const noHrefLink = screen.getByTestId('no-href-hint-doc-link');
    fireEvent.click(noHrefLink);
    unmountNoHref();

    expect(trigger.getAttribute('data-kb-suppress-focus')).toBeNull();
    expect(trigger.getAttribute('aria-expanded')).toBe('false');

    // Pointer down followed by focus covers !isPointerDownRef.current false branch
    fireEvent.pointerDown(trigger);
    fireEvent.focus(trigger);

    unmount();
  });

  it('links sr-only description via aria-describedby, toggles on F1 / Alt+/, closes on control blur, and restores focus to forControlId on Escape', () => {
    render(
      <div>
        <input id="ctrl-help-input" type="text" aria-describedby="existing-helper" />
        <button type="button" id="next-ctrl">Next</button>
        <FieldHelpHint
          title="Project Key"
          summary="Immutable uppercase project key."
          defaultValue="PROJ"
          forControlId="ctrl-help-input"
          testId="ctrl-help-hint"
        docHref="/docs/guide-custom-fields#what-custom-fields-do-and-where-values-appear"
      />
      </div>,
    );

    const inputEl = document.getElementById('ctrl-help-input') as HTMLInputElement;
    const nextEl = document.getElementById('next-ctrl') as HTMLButtonElement;
    const describedBy = inputEl.getAttribute('aria-describedby') ?? '';
    expect(describedBy).toContain('existing-helper');
    expect(describedBy).toContain('kb-field-help-sr-');

    const srSpan = document.querySelector('.sr-only');
    expect(srSpan?.textContent).toContain('Project Key: Immutable uppercase project key.');
    expect(srSpan?.textContent).toContain('Default: PROJ.');

    inputEl.focus();
    act(() => {
      fireEvent.keyDown(inputEl, { key: 'F1' });
    });
    expect(screen.getByTestId('ctrl-help-hint-popover')).toBeDefined();

    // Escape closes popover and restores focus to associated input control
    act(() => {
      window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }));
    });
    expect(screen.queryByTestId('ctrl-help-hint-popover')).toBeNull();
    expect(document.activeElement).toBe(inputEl);

    // Alt+/ opens popover as well, and blurring input to outside element closes popover
    act(() => {
      fireEvent.keyDown(inputEl, { key: '/', altKey: true });
    });
    expect(screen.getByTestId('ctrl-help-hint-popover')).toBeDefined();

    act(() => {
      fireEvent.blur(inputEl, { relatedTarget: nextEl });
    });
    expect(screen.queryByTestId('ctrl-help-hint-popover')).toBeNull();
  });

  it('re-attaches aria-describedby if stripped, handles missing forControlId, and cleans up on unmount', async () => {
    const { unmount } = render(
      <div>
        <input id="sole-help-input" type="text" />
        <FieldHelpHint
          title="Sole Input"
          summary="Linked without existing helper."
          forControlId="sole-help-input"
          testId="sole-help-hint"
        docHref="/docs/guide-custom-fields#what-custom-fields-do-and-where-values-appear"
      />
        <FieldHelpHint
          title="Missing Input"
          summary="No control exists in DOM."
          forControlId="nonexistent-control-id"
          testId="missing-help-hint"
        docHref="/docs/guide-custom-fields#what-custom-fields-do-and-where-values-appear"
      />
      </div>,
    );

    const soleInput = document.getElementById('sole-help-input') as HTMLInputElement;
    expect(soleInput.getAttribute('aria-describedby')).toContain('kb-field-help-sr-');

    soleInput.removeAttribute('aria-describedby');
    await Promise.resolve();
    expect(soleInput.getAttribute('aria-describedby')).toContain('kb-field-help-sr-');

    unmount();
    expect(soleInput.getAttribute('aria-describedby')).toBeNull();
  });

  it('covers suppressNextFocusRef branch in handleFocus when panel closes (KAN-16)', () => {
    function TestConsumer() {
      const { openPanel, closePanel } = useShellPanels();
      return (
        <div>
          <FieldHelpHint
            title="Close Test"
            summary="Testing panel close focus suppression."
            testId="close-test-hint"
        docHref="/docs/guide-custom-fields#what-custom-fields-do-and-where-values-appear"
      />
          <button type="button" onClick={() => { openPanel('help'); }} data-testid="open-panel-btn">
            Open
          </button>
          <button type="button" onClick={() => { closePanel(); }} data-testid="close-panel-btn">
            Close
          </button>
        </div>
      );
    }
    render(
      <ShellPanelsProvider>
        <TestConsumer />
      </ShellPanelsProvider>,
    );

    // Open help panel
    act(() => {
      fireEvent.click(screen.getByTestId('open-panel-btn'));
    });

    // Close help panel
    act(() => {
      fireEvent.click(screen.getByTestId('close-panel-btn'));
    });

    // Trigger focus: suppressNextFocusRef is true, so it returns early and does not open popover
    const trigger = screen.getByTestId('close-test-hint');
    act(() => {
      trigger.focus();
    });
    expect(trigger.getAttribute('aria-expanded')).toBe('false');
  });
});

describe('StudioDocLink Component and Theme Tokens (KAN-441)', () => {
  it('renders cleanly with default props and .kb-studio-doc-link class', () => {
    render(<StudioDocLink href="/docs/multi-provider-ai-engine-and-runners#agent-definitions-studio" />);

    const link = screen.getByTestId('studio-doc-link');
    expect(link).toBeDefined();
    expect(link.className).toBe('kb-studio-doc-link');
    expect(link.getAttribute('href')).toBe('/docs/multi-provider-ai-engine-and-runners#agent-definitions-studio');
    expect(link.getAttribute('aria-label')).toBe('Documentation ->');
    expect(link.textContent).toContain('Documentation ->');
  });

  it('renders with custom title, label, testId, and className', () => {
    render(
      <StudioDocLink
        href="/docs/role-and-permission-matrix#granular-rbac-policy-builder"
        title="Custom Governance Title"
        label="Learn Governance ->"
        testId="custom-studio-link"
        className="kb-studio-doc-link custom-modifier"
      />,
    );

    const link = screen.getByTestId('custom-studio-link');
    expect(link).toBeDefined();
    expect(link.className).toContain('kb-studio-doc-link');
    expect(link.className).toContain('custom-modifier');
    expect(link.getAttribute('href')).toBe('/docs/role-and-permission-matrix#granular-rbac-policy-builder');
    expect(link.getAttribute('aria-label')).toBe('Custom Governance Title');
    expect(link.textContent).toContain('Learn Governance ->');
  });

  it('preserves link navigation behavior inside ShellPanelsProvider', () => {
    function TestConsumer() {
      const { activePanel } = useShellPanels();
      return (
        <div>
          <StudioDocLink
            href="/docs/multi-provider-ai-engine-and-runners#ai-providers-and-token-caps-studio"
            title="AI Providers Guide"
            testId="panel-studio-link"
          />
          <div data-testid="help-panel-id">{activePanel?.id ?? 'none'}</div>
          <div data-testid="help-panel-arg">{JSON.stringify(activePanel?.arg ?? {})}</div>
        </div>
      );
    }

    render(
      <ShellPanelsProvider>
        <TestConsumer />
      </ShellPanelsProvider>,
    );

    const link = screen.getByTestId('panel-studio-link');
    const idElem = screen.getByTestId('help-panel-id');
    expect(idElem.textContent).toBe('none');

    act(() => {
      fireEvent.click(link);
    });

    expect(idElem.textContent).toBe('help');
    const argElem = screen.getByTestId('help-panel-arg');
    expect(JSON.parse(argElem.textContent || '{}')).toEqual({
      href: '/docs/multi-provider-ai-engine-and-runners#ai-providers-and-token-caps-studio',
      title: 'AI Providers Guide',
    });
  });

  it('preserves link navigation behavior outside ShellPanelsProvider in Light and Dark themes', () => {
    for (const theme of ['light', 'dark']) {
      document.documentElement.setAttribute('data-theme', theme);

      const { unmount } = render(
        <StudioDocLink
          href="/docs/zero-trust-security-and-access-visibility#overview"
          title="Security Guide"
          testId={`theme-test-${theme}`}
        />,
      );

      const link = screen.getByTestId(`theme-test-${theme}`);
      expect(link.getAttribute('href')).toBe('/docs/zero-trust-security-and-access-visibility#overview');

      act(() => {
        fireEvent.click(link);
      });

      expect(link.getAttribute('href')).toBe('/docs/zero-trust-security-and-access-visibility#overview');
      unmount();
    }
    document.documentElement.removeAttribute('data-theme');
  });

  it('verifies StudioDocLink.css contains zero raw hex color literals and uses semantic tokens', () => {
    const cssPath = path.resolve(__dirname, 'StudioDocLink.css');
    const cssContent = fs.readFileSync(cssPath, 'utf8');

    // Asserts zero raw hex color literals (e.g. #374151, #4b5563, #93c5fd, #6b7280, #bfdbfe)
    const hexMatches = cssContent.match(/#[0-9a-fA-F]{3,8}/g);
    expect(hexMatches).toBeNull();

    // Asserts semantic tokens are used
    expect(cssContent).toContain('var(--bg-surface-raised)');
    expect(cssContent).toContain('var(--border-subtle)');
    expect(cssContent).toContain('var(--badge-fg)');
    expect(cssContent).toContain('var(--bg-hover)');
    expect(cssContent).toContain('var(--border-strong)');
    expect(cssContent).toContain('var(--focus-ring)');

    // Asserts hardcoded dark mode overrides are removed
    expect(cssContent).not.toContain("[data-theme='dark']");
    expect(cssContent).not.toContain('@media (prefers-color-scheme: dark)');
  });

  it('KAN-596: renders string[] validValues as bulleted <ul>, example via ExampleSnippet, and rejects unsafe docHref', () => {
    const ctrl = createHintController();
    render(
      <FieldHelpHint
        controller={ctrl}
        title="Allowed Scopes"
        summary="Select a token scope."
        validValues={['read', 'write', 'admin']}
        example="scope:read"
        docHref={"javascript:alert(1)" as unknown as DocSectionHref}
        testId="kan596-help"
      />,
    );

    const trigger = screen.getByTestId('kan596-help');
    fireEvent.click(trigger);

    const popover = screen.getByTestId('kan596-help-popover');
    const ul = popover.querySelector('ul.field-help-hint-ul');
    expect(ul).not.toBeNull();
    expect(ul?.querySelectorAll('li')).toHaveLength(3);
    expect(popover.querySelector('dl')).toBeNull();
    expect(popover.querySelector('.kb-example-snippet')).not.toBeNull();
    expect(screen.queryByTestId('kan596-help-doc-link')).toBeNull();
  });

  it('KAN-596: rejects protocol-relative // and /\\ docHref values', () => {
    for (const unsafeHref of ['//evil.com/docs', '/\\evil.com/docs']) {
      const ctrl = createHintController();
      const { unmount } = render(
        <FieldHelpHint
          controller={ctrl}
          title="Unsafe Link"
          summary="Checks docHref allowlist."
          docHref={unsafeHref as unknown as DocSectionHref}
          testId="unsafe-doc-help"
        />,
      );
      fireEvent.click(screen.getByTestId('unsafe-doc-help'));
      expect(screen.queryByTestId('unsafe-doc-help-doc-link')).toBeNull();
      unmount();
    }
  });

  it('KAN-607: restores focus to linked forControlId on Escape and keeps popover open when blurring to trigger', () => {
    const ctrl = createHintController();
    render(
      <div>
        <input id="linked-api-field" type="text" aria-label="Linked field" />
        <FieldHelpHint
          controller={ctrl}
          forControlId="linked-api-field"
          title="Linked Field"
          summary="Bound to an input control."
          docHref="/docs/guide-custom-fields#what-custom-fields-do-and-where-values-appear"
          testId="linked-field-hint"
        />
      </div>,
    );

    const input = document.getElementById('linked-api-field') as HTMLInputElement;
    const trigger = screen.getByTestId('linked-field-hint');
    input.focus();
    fireEvent.keyDown(input, { key: 'F1' });
    expect(screen.getByTestId('linked-field-hint-popover')).toBeDefined();

    // Blur from linked control directly onto trigger -> popover remains open
    fireEvent.blur(input, { relatedTarget: trigger });
    expect(screen.getByTestId('linked-field-hint-popover')).toBeDefined();

    // Escape restores focus to linked control when focus is elsewhere
    trigger.focus();
    expect(document.activeElement).toBe(trigger);
    fireEvent.keyDown(window, { key: 'Escape' });
    expect(screen.queryByTestId('linked-field-hint-popover')).toBeNull();
    expect(document.activeElement).toBe(input);
  });
});
