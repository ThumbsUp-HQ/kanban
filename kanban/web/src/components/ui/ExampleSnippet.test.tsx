import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { ExampleSnippet } from './ExampleSnippet';

describe('ExampleSnippet', () => {
  it('renders label and value with zero inline styles', () => {
    const { container } = render(
      <ExampleSnippet label="Try:" value="KAN-596" testId="snippet-block" />,
    );

    const el = screen.getByTestId('snippet-block');
    expect(el.tagName).toBe('DIV');
    expect(screen.getByText('Try:')).toBeDefined();
    expect(screen.getByText('KAN-596')).toBeDefined();
    expect(container.querySelectorAll('[style]')).toHaveLength(0);
  });

  it('renders inline span when inline=true', () => {
    const { container } = render(
      <ExampleSnippet inline value="status:open" testId="snippet-inline" />,
    );

    const el = screen.getByTestId('snippet-inline');
    expect(el.tagName).toBe('SPAN');
    expect(el.className).toContain('kb-example-snippet--inline');
    expect(container.querySelectorAll('[style]')).toHaveLength(0);
  });

  it('copies value to clipboard and shows Copied feedback when copyable=true', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, 'clipboard', {
      value: { writeText },
      configurable: true,
    });

    render(<ExampleSnippet value="uv run pytest" copyable testId="snippet-copy" />);
    const btn = screen.getByRole('button', { name: /Copy example uv run pytest/i });
    fireEvent.click(btn);

    await waitFor(() => {
      expect(writeText).toHaveBeenCalledWith('uv run pytest');
      expect(screen.getByText('Copied')).toBeDefined();
    });

    await new Promise((r) => setTimeout(r, 1550));
    await waitFor(() => {
      expect(screen.getByText('Copy')).toBeDefined();
    });
  });

  it('resets copied state cleanly when clipboard write rejects', async () => {
    const writeText = vi.fn().mockRejectedValue(new Error('Clipboard denied'));
    Object.defineProperty(navigator, 'clipboard', {
      value: { writeText },
      configurable: true,
    });

    render(<ExampleSnippet value="denied-cmd" copyable testId="snippet-deny" />);
    fireEvent.click(screen.getByRole('button', { name: /Copy example denied-cmd/i }));

    await waitFor(() => {
      expect(writeText).toHaveBeenCalledWith('denied-cmd');
      expect(screen.getByText('Copy')).toBeDefined();
    });
  });
});
