# Primary Source Excerpts - KAN-933 (Round 2)

## `TimelineView.tsx` - Offscreen-left marker (`clamped.isOffscreenLeft`)
```tsx
159:   }, [clamped.isOffscreenLeft, clamped.startX, clamped.width]);
160: 
161:   if (clamped.isOffscreenLeft) {
162:     let offscreenClass = 'timeline-bar timeline-bar--clamped-left timeline-bar--offscreen-left';
163:     if (isOverdue) offscreenClass += ' timeline-bar--overdue';
164:     const offscreenAriaLabel = `Schedule for ${issue.key}: from ${geom.startDate} to ${geom.dueDate}, ended before ${timelineStartDate}. Activate to jump to schedule.`;
165:     return (
166:       <div
167:         ref={barRef}
168:         className={offscreenClass}
169:         tabIndex={0}
170:         role="button"
171:         aria-label={offscreenAriaLabel}
172:         title={offscreenAriaLabel}
173:         onClick={(e) => {
174:           e.stopPropagation();
175:           onJumpToDate?.(geom.startDate);
176:         }}
177:         onKeyDown={(e) => {
178:           if (e.key === 'Enter' || e.key === ' ') {
179:             e.preventDefault();
```

## `TimelineView.tsx` - Unified `daysCount` & CSSOM track width sync
```tsx
409:     window.addEventListener('resize', measure);
410:     return () => {
411:       window.removeEventListener('resize', measure);
412:     };
413:   }, []);
414: 
415:   const daysCount = useMemo(() => {
416:     let maxIssueDays = 0;
417:     for (const issue of effIssues) {
418:       const geom = computeBarGeometry(
419:         issue.start_date,
420:         issue.due_date,
421:         timelineStartDate,
422:         pxPerDay
423:       );
424:       if (geom) {
425:         const rawWidth = getRenderedBarRawWidth(geom);
426:         const rawEndX = geom.startX + rawWidth;
427:         if (rawEndX > 0) {
428:           const requiredDays = Math.ceil(rawEndX / pxPerDay);
429:           if (Number.isFinite(requiredDays) && requiredDays > maxIssueDays) {
430:             maxIssueDays = requiredDays;
431:           }
432:         }
433:       }
434:     }
435:     const minContainerDays = containerWidth > 0 ? Math.ceil(containerWidth / pxPerDay) : 0;
436:     return Math.min(maxDaysCap, Math.max(baseDaysCount, maxIssueDays, minContainerDays));
```

## `calendarTimeline.css` - Unified widths & offscreen-left style
```css
604: 
605: .timeline-scale-header {
606:   height: 40px;
607:   min-height: 40px;
608:   width: 100%;
609:   min-width: 100%;
610:   display: flex;
611:   border-bottom: 1px solid var(--border-subtle);
612:   background: var(--bg-surface-raised, #ffffff);
613:   position: sticky;
614:   top: 0;
615:   z-index: 3;
616:   box-sizing: border-box;
...
740: .timeline-bar--offscreen-left {
741:   width: auto;
742:   max-width: 132px;
743:   opacity: 0.92;
744:   cursor: pointer;
745:   border: 1px dashed rgba(255, 255, 255, 0.72);
746:   border-left-style: solid;
```
