import React, { useState, type JSX } from 'react';
import type { components } from '../../../api/schema.gen';

type CfdPoint = components['schemas']['CfdPoint'];
type CfdStateMeta = components['schemas']['CfdStateMeta'];

export interface CfdAreaChartProps {
  points: CfdPoint[];
  states?: CfdStateMeta[];
  isLoading?: boolean;
}

function computeYTicks(rawMax: number): { ticks: number[]; scaleMax: number } {
  const safeMax = Number.isFinite(rawMax) && rawMax > 0 ? rawMax : 0;
  if (safeMax === 0) {
    return { ticks: [0], scaleMax: 1 };
  }
  if (safeMax === 1) {
    return { ticks: [0, 1], scaleMax: 1 };
  }
  if (safeMax === 2) {
    return { ticks: [0, 1, 2], scaleMax: 2 };
  }

  const targetIntervals = 4;
  const roughStep = safeMax / targetIntervals;
  const mag = Math.pow(10, Math.floor(Math.log10(roughStep)));
  const norm = roughStep / mag;
  let niceNorm = 10;
  if (norm <= 1) niceNorm = 1;
  else if (norm <= 2) niceNorm = 2;
  else if (norm <= 2.5) niceNorm = 2.5;
  else if (norm <= 5) niceNorm = 5;

  const step = Math.max(1, Math.round(niceNorm * mag));
  const scaleMax = Math.ceil(safeMax / step) * step;
  const ticks: number[] = [];
  for (let v = 0; v <= scaleMax; v += step) {
    ticks.push(v);
  }
  return { ticks, scaleMax };
}

interface XTick {
  idx: number;
  label: string;
  anchor: 'start' | 'middle' | 'end';
}

function computeXTicks(points: CfdPoint[], first: CfdPoint, last: CfdPoint): XTick[] {
  const n = points.length;
  if (n === 1) {
    return [{ idx: 0, label: first.date, anchor: 'middle' }];
  }
  if (n === 2) {
    return [
      { idx: 0, label: first.date, anchor: 'start' },
      { idx: 1, label: last.date, anchor: 'end' },
    ];
  }

  const ticks: XTick[] = [{ idx: 0, label: first.date, anchor: 'start' }];
  const minGap = Math.max(1, Math.ceil((n - 1) * 0.12));

  // Detect monthly boundaries across multi-month windows
  const monthStarts: { idx: number; date: string }[] = [];
  let prevMonth = first.date.slice(0, 7);
  for (const [i, cur] of points.entries()) {
    if (i === 0 || i >= n - 1) continue;
    const month = cur.date.slice(0, 7);
    if (month !== prevMonth) {
      monthStarts.push({ idx: i, date: cur.date });
      prevMonth = month;
    }
  }

  const maxIntermediate = 5;
  let candidates: { idx: number; date: string }[] = [];
  if (monthStarts.length > 0) {
    const filtered = monthStarts.filter((entry) => entry.idx >= minGap && n - 1 - entry.idx >= minGap);
    if (filtered.length <= maxIntermediate) {
      candidates = filtered;
    } else {
      const stride = Math.ceil(filtered.length / maxIntermediate);
      candidates = filtered.filter((_, pos) => pos % stride === 0).slice(0, maxIntermediate);
    }
  } else if (n >= 10) {
    const intervals = Math.min(4, Math.floor((n - 1) / minGap));
    for (let k = 1; k < intervals; k += 1) {
      const idx = Math.round((k / intervals) * (n - 1));
      const pt = points[idx];
      if (pt) {
        candidates.push({ idx, date: pt.date });
      }
    }
  }

  let lastKept = 0;
  for (const entry of candidates) {
    if (entry.idx - lastKept >= minGap) {
      ticks.push({ idx: entry.idx, label: entry.date, anchor: 'middle' });
      lastKept = entry.idx;
    }
  }

  ticks.push({ idx: n - 1, label: last.date, anchor: 'end' });
  return ticks;
}

export function CfdAreaChart({
  points,
  states = [],
  isLoading = false,
}: CfdAreaChartProps): JSX.Element {
  const [showTable, setShowTable] = useState(false);

  if (isLoading) {
    return (
      <div className="kb-chart-card" data-testid="cfd-loading">
        <p>Loading Cumulative Flow Diagram...</p>
      </div>
    );
  }

  const first = points[0];
  const latest = points[points.length - 1];
  if (!first || !latest) {
    return (
      <div className="kb-chart-card" data-testid="cfd-empty">
        <p className="kb-flow-empty">No flow telemetry data in this time window.</p>
      </div>
    );
  }

  const width = 800;
  const height = 300;
  const padLeft = 50;
  const padRight = 24;
  const padTop = 20;
  const padBottom = 40;
  const chartW = width - padLeft - padRight;
  const chartH = height - padTop - padBottom;

  const rawMax = Math.max(0, ...points.map((p) => p.total));
  const { ticks: yTicks, scaleMax } = computeYTicks(rawMax);
  const xTicks = computeXTicks(points, first, latest);
  const n = points.length;

  const startedStates = states
    .filter((s) => s.state_group === 'started')
    .sort((a, b) => a.sort_order - b.sort_order);

  // Build coordinate stacks for each point
  // Layers from bottom to top: completed, started, unstarted, backlog, cancelled
  const xCoord = (idx: number): number => padLeft + (n > 1 ? (idx / (n - 1)) * chartW : chartW / 2);
  const yCoord = (val: number): number => padTop + chartH - (val / scaleMax) * chartH;

  const stackCompleted: { x: number; y0: number; y1: number }[] = [];
  const stackStarted: { x: number; y0: number; y1: number }[] = [];
  const stackUnstarted: { x: number; y0: number; y1: number }[] = [];
  const stackBacklog: { x: number; y0: number; y1: number }[] = [];

  points.forEach((p, idx) => {
    const x = xCoord(idx);
    const c = p.completed;
    const s = p.started;
    const u = p.unstarted;
    const b = p.backlog;

    const yBase = yCoord(0);
    const yC = yCoord(c);
    const yS = yCoord(c + s);
    const yU = yCoord(c + s + u);
    const yB = yCoord(c + s + u + b);

    stackCompleted.push({ x, y0: yBase, y1: yC });
    stackStarted.push({ x, y0: yC, y1: yS });
    stackUnstarted.push({ x, y0: yS, y1: yU });
    stackBacklog.push({ x, y0: yU, y1: yB });
  });

  const makeAreaPath = (stack: { x: number; y0: number; y1: number }[]): string => {
    const topPoints = stack.map((s) => `${String(s.x)},${String(s.y1)}`).join(' L ');
    const bottomPoints = [...stack].reverse().map((s) => `${String(s.x)},${String(s.y0)}`).join(' L ');
    return `M ${topPoints} L ${bottomPoints} Z`;
  };

  const pathCompleted = makeAreaPath(stackCompleted);
  const pathStarted = makeAreaPath(stackStarted);
  const pathUnstarted = makeAreaPath(stackUnstarted);
  const pathBacklog = makeAreaPath(stackBacklog);

  return (
    <div className="kb-chart-card" data-testid="cfd-area-chart-card">
      <div className="kb-chart-header">
        <div>
          <h2>
            <span>📈</span> Cumulative Flow Diagram (CFD)
          </h2>
          <p className="kb-chart-subtitle">
            Daily distribution of work item states replayed across the analysis window
          </p>
        </div>
        <div className="kb-chart-actions">
          <button
            type="button"
            className="kb-btn-table-toggle"
            data-testid="cfd-table-toggle"
            onClick={() => { setShowTable(!showTable); }}
            aria-expanded={showTable}
            aria-controls="cfd-data-table"
          >
            {showTable ? 'Hide Table' : 'Show Table (A11y)'}
          </button>
        </div>
      </div>

      <div className="kb-percentile-badges" data-testid="cfd-legend">
        <span className="kb-state-legend-pill kb-state-legend-pill--completed" data-testid="cfd-legend-completed">
          <span className="kb-cfd-legend-dot kb-cfd-dot-completed" aria-hidden="true" /> Completed: {latest.completed}
        </span>
        <span className="kb-state-legend-pill kb-state-legend-pill--started" data-testid="cfd-legend-started">
          <span className="kb-cfd-legend-dot kb-cfd-dot-started" aria-hidden="true" /> In Progress (Started): {latest.started}
        </span>
        <span className="kb-state-legend-pill kb-state-legend-pill--unstarted" data-testid="cfd-legend-unstarted">
          <span className="kb-cfd-legend-dot kb-cfd-dot-unstarted" aria-hidden="true" /> Unstarted: {latest.unstarted}
        </span>
        <span className="kb-state-legend-pill kb-state-legend-pill--backlog" data-testid="cfd-legend-backlog">
          <span className="kb-cfd-legend-dot kb-cfd-dot-backlog" aria-hidden="true" /> Backlog: {latest.backlog}
        </span>
      </div>

      {startedStates.length > 1 && (
        <p className="kb-cfd-wip-note" data-testid="cfd-started-breakdown-note">
          Active WIP Count aggregates {startedStates.length} started states ({startedStates.map((s) => s.name).join(', ')}), so it may exceed a single Board lane.
        </p>
      )}

      <div className="kb-chart-svg-container">
        <svg
          className="kb-chart-svg"
          viewBox="0 0 800 300"
          role="img"
          aria-label="Cumulative Flow Diagram stacked area chart"
        >
          <title>Cumulative Flow Diagram</title>
          <desc>Stacked area chart showing completed, started, unstarted, and backlog counts over time.</desc>

          {/* Grid lines */}
          {yTicks.map((tick) => (
            <line
              key={`grid-${String(tick)}`}
              x1={padLeft}
              y1={yCoord(tick)}
              x2={width - padRight}
              y2={yCoord(tick)}
              stroke={tick === 0 ? 'var(--border-strong, #d1d5db)' : 'var(--border-subtle, #e5e7eb)'}
              strokeDasharray={tick === 0 ? undefined : '4 4'}
            />
          ))}

          {/* Stacked Areas (opaque fills matching legend swatches identically) */}
          <path d={pathBacklog} fill="var(--state-backlog-fg, #94a3b8)" fillOpacity="1" data-testid="cfd-area-backlog" />
          <path d={pathUnstarted} fill="var(--state-unstarted-fg, #60a5fa)" fillOpacity="1" data-testid="cfd-area-unstarted" />
          <path d={pathStarted} fill="var(--state-started-fg, #f59e0b)" fillOpacity="1" data-testid="cfd-area-started" />
          <path d={pathCompleted} fill="var(--state-completed-fg, #10b981)" fillOpacity="1" data-testid="cfd-area-completed" />

          {/* Y-axis tick labels */}
          {yTicks.map((tick) => (
            <text
              key={`y-tick-${String(tick)}`}
              x={padLeft - 8}
              y={yCoord(tick) + 4}
              textAnchor="end"
              fontSize="10"
              fill="var(--fg-secondary, #4b5563)"
              data-testid={`cfd-y-tick-${String(tick)}`}
            >
              {tick}
            </text>
          ))}

          {/* X-axis date ticks */}
          {xTicks.map((tick) => (
            <text
              key={`x-tick-${String(tick.idx)}-${tick.label}`}
              x={xCoord(tick.idx)}
              y={height - 10}
              textAnchor={tick.anchor}
              fontSize="10"
              fill="var(--fg-secondary, #4b5563)"
              data-testid={`cfd-x-tick-${tick.label}`}
            >
              {tick.label}
            </text>
          ))}
        </svg>
      </div>

      {showTable && (
        <div className="kb-analytics-table-wrapper">
          <table
            className="kb-analytics-table"
            id="cfd-data-table"
            data-testid="cfd-data-table"
            aria-label="CFD Data Table"
          >
            <thead>
              <tr>
                <th>Date</th>
                <th>Completed</th>
                <th>In Progress (Started)</th>
                <th>Unstarted</th>
                <th>Backlog</th>
                <th>Total</th>
              </tr>
            </thead>
            <tbody>
              {points.map((p) => (
                <tr key={p.date}>
                  <td>{p.date}</td>
                  <td>{p.completed}</td>
                  <td>{p.started}</td>
                  <td>{p.unstarted}</td>
                  <td>{p.backlog}</td>
                  <td>{p.total}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
