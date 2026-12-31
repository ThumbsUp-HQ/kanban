# KAN-945 Primary Source Excerpts

## 1. `kanban/web/src/features/analytics/charts/CfdAreaChart.tsx` (`L218-L231`)
```tsx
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
```

## 2. `kanban/web/src/features/analytics/FlowAnalyticsPage.css` (`L252-L309`)
```css
/* Semantic CFD State Legend Pills (KAN-945) */
.kb-state-legend-pill { display: inline-flex; align-items: center; gap: 6px; padding: 6px 12px; border-radius: 6px; font-size: 0.8125rem; font-weight: 600; }
.kb-state-legend-pill--completed { background: var(--state-completed-bg); color: var(--state-completed-fg); border: 1px solid var(--state-completed-border); }
.kb-state-legend-pill--started { background: var(--state-started-bg); color: var(--state-started-fg); border: 1px solid var(--state-started-border); }
.kb-state-legend-pill--unstarted { background: var(--state-unstarted-bg); color: var(--state-unstarted-fg); border: 1px solid var(--state-unstarted-border); }
.kb-state-legend-pill--backlog { background: var(--state-backlog-bg); color: var(--state-backlog-fg); border: 1px solid var(--state-backlog-border); }
```

## 3. `kanban/web/src/features/standalone/StandaloneStatusPanel.tsx` (`L157-L159`, `L203-L206`, `L542-L558`)
```tsx
  const dialogRef = useRef<HTMLDivElement | null>(null);
  const titleRef = useRef<HTMLHeadingElement | null>(null);
...
    const initialFocusTarget = titleRef.current ?? dialogEl;
    initialFocusTarget.focus();
...
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-label="Standalone deployment status"
        tabIndex={-1}
        className="standalone-panel"
      >
        <div className="standalone-panel__header">
          <h2 ref={titleRef} tabIndex={-1} className="standalone-panel__title">
            System Storage, Backups & Deployment
          </h2>
```

## 4. `kanban/web/src/api/realtime.ts` (`L817-L824`)
```ts
        if (code !== 'NOT_FOUND') {
          console.warn(
            '[RealtimeClient] Subscription error (%s) for channel %s',
            safeCode,
            safeChannel || '(unknown)',
          );
        }
```
