import { describe, expect, it } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import fs from 'node:fs';
import path from 'node:path';
import { CfdAreaChart } from './CfdAreaChart';

const SAMPLE_POINTS = [
  { date: '2026-10-01', backlog: 10, unstarted: 5, started: 4, completed: 2, cancelled: 0, total: 21 },
  { date: '2026-10-15', backlog: 8, unstarted: 6, started: 5, completed: 6, cancelled: 0, total: 25 },
];

describe('CfdAreaChart (KAN-945)', () => {
  it('renders semantic state legend pills without bare kb-badge or percentile classes', () => {
    const { container } = render(
      <CfdAreaChart
        points={SAMPLE_POINTS}
        states={[
          { id: 's1', name: 'In Progress', state_group: 'started', color_hex: '#f59e0b', sort_order: 1 },
          { id: 's2', name: 'In Review', state_group: 'started', color_hex: '#d97706', sort_order: 2 },
        ]}
      />,
    );

    const expectedStates = ['completed', 'started', 'unstarted', 'backlog'] as const;
    for (const state of expectedStates) {
      const pill = screen.getByTestId(`cfd-legend-${state}`);
      expect(pill.classList.contains('kb-state-legend-pill')).toBe(true);
      expect(pill.classList.contains(`kb-state-legend-pill--${state}`)).toBe(true);
      expect(pill.classList.contains('kb-badge')).toBe(false);
      expect(pill.classList.contains('kb-badge-p95')).toBe(false);
      expect(pill.classList.contains('kb-badge-p85')).toBe(false);
      expect(pill.classList.contains('kb-badge-p50')).toBe(false);
      expect(pill.getAttribute('style')).toBeNull();
      expect(pill.querySelector(`.kb-cfd-dot-${state}`)).not.toBeNull();
    }

    expect(container.querySelector('[data-testid="cfd-legend"] .kb-badge')).toBeNull();
    expect(screen.getByTestId('cfd-started-breakdown-note').textContent).toContain(
      'Active WIP Count aggregates 2 started states (In Progress, In Review)',
    );
  });

  it('omits the started-state WIP breakdown note when states is empty or has a single started state', () => {
    // Intended behavior: breakdown note only appears when 2+ started-group states aggregate into Active WIP Count.
    const { rerender } = render(<CfdAreaChart points={SAMPLE_POINTS} states={[]} />);
    expect(screen.queryByTestId('cfd-started-breakdown-note')).toBeNull();

    rerender(
      <CfdAreaChart
        points={SAMPLE_POINTS}
        states={[
          { id: 's1', name: 'In Progress', state_group: 'started', color_hex: '#f59e0b', sort_order: 1 },
          { id: 's2', name: 'Done', state_group: 'completed', color_hex: '#10b981', sort_order: 2 },
        ]}
      />,
    );
    expect(screen.queryByTestId('cfd-started-breakdown-note')).toBeNull();
  });

  it('backs semantic CFD state legend pills with --state-*-{fg,bg,border} tokens in FlowAnalyticsPage.css', () => {
    const cssPath = path.resolve(__dirname, '../FlowAnalyticsPage.css');
    const css = fs.readFileSync(cssPath, 'utf8');

    for (const state of ['completed', 'started', 'unstarted', 'backlog'] as const) {
      const match = new RegExp(`\\.kb-state-legend-pill--${state}\\s*\\{([^}]+)\\}`).exec(css);
      expect(match).not.toBeNull();
      const block = match?.[1] ?? '';
      expect(block).toContain(`var(--state-${state}-bg)`);
      expect(block).toContain(`var(--state-${state}-fg)`);
      expect(block).toContain(`var(--state-${state}-border)`);
    }
  });

  it('renders loading, empty, and accessible data table toggle states', () => {
    const { rerender } = render(<CfdAreaChart points={[]} isLoading />);
    expect(screen.getByTestId('cfd-loading')).toBeTruthy();

    rerender(<CfdAreaChart points={[]} />);
    expect(screen.getByTestId('cfd-empty')).toBeTruthy();

    rerender(<CfdAreaChart points={SAMPLE_POINTS} />);
    const toggle = screen.getByTestId('cfd-table-toggle');
    expect(screen.queryByTestId('cfd-data-table')).toBeNull();
    fireEvent.click(toggle);
    expect(screen.getByTestId('cfd-data-table')).toBeTruthy();
    expect(toggle.getAttribute('aria-expanded')).toBe('true');
  });
});
