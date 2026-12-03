import { describe, it, expect } from 'vitest';
import { render, screen } from '@testing-library/react';
import { Callout, type CalloutVariant } from './Callout';

describe('Callout', () => {
  const variants: CalloutVariant[] = ['info', 'tip', 'important', 'warning', 'danger'];

  it.each(variants)('renders %s variant with role="note", zero role="alert", and zero inline styles', (variant) => {
    const { container } = render(
      <Callout variant={variant} title={`Title ${variant}`} testId={`callout-${variant}`}>
        Body for {variant}
      </Callout>,
    );

    const el = screen.getByTestId(`callout-${variant}`);
    expect(el.getAttribute('role')).toBe('note');
    expect(el.getAttribute('data-callout-variant')).toBe(variant);
    expect(screen.getByText(`Title ${variant}`)).toBeDefined();
    expect(screen.getByText(`Body for ${variant}`)).toBeDefined();
    expect(container.querySelectorAll('[role="alert"]')).toHaveLength(0);
    expect(container.querySelectorAll('[style]')).toHaveLength(0);
  });

  it('renders body-only callout without title and supports compact + actions', () => {
    const { container } = render(
      <Callout
        variant="tip"
        compact
        actions={<button type="button">Action</button>}
        testId="callout-compact"
      >
        Compact tip body
      </Callout>,
    );

    const el = screen.getByTestId('callout-compact');
    expect(el.className).toContain('kb-callout--compact');
    expect(screen.getByText('Compact tip body')).toBeDefined();
    expect(screen.getByRole('button', { name: 'Action' })).toBeDefined();
    expect(container.querySelectorAll('[style]')).toHaveLength(0);
  });

  it('supports collapsible details/summary with defaultOpen and default title fallback', () => {
    const { container } = render(
      <Callout variant="warning" collapsible defaultOpen={false} testId="callout-collapsible">
        Hidden until expanded
      </Callout>,
    );

    const details = container.querySelector('details');
    expect(details).not.toBeNull();
    expect(details?.hasAttribute('open')).toBe(false);
    expect(screen.getByText('Warning')).toBeDefined();
    expect(container.querySelectorAll('[role="alert"]')).toHaveLength(0);
    expect(container.querySelectorAll('[style]')).toHaveLength(0);
  });

  it('supports actions on both titled and collapsible callouts', () => {
    const r1 = render(
      <Callout title="With Actions" actions={<button type="button">HeaderAct</button>}>
        Body
      </Callout>,
    );
    expect(screen.getByRole('button', { name: 'HeaderAct' })).toBeDefined();
    r1.unmount();

    const r2 = render(
      <Callout collapsible defaultOpen actions={<button type="button">CollapsibleAct</button>}>
        Collapsible Body
      </Callout>,
    );
    expect(screen.getByRole('button', { name: 'CollapsibleAct' })).toBeDefined();
    r2.unmount();
  });
});
