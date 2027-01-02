# Primary Source Excerpts - KAN-951

Generated programmatically from disk. `@media` matches in `MediaViewport.css`: `0` (total lines: `312`).

## `kanban/web/src/editor/media/MediaViewport.css:L1-L99` - Container, lightbox min-height: 0, canvas flex, and keyframe rules (0 @media blocks)
```
1: /**
2:  * Media Viewport & Lightbox Breathable Styles (KB-P3-48, S5.4, S6.1).
3:  * Strictly compliant with CSP style-src 'self' (zero inline style attributes).
4:  */
5: 
6: .media-viewport {
7:   position: relative;
8:   display: flex;
9:   flex-direction: column;
10:   width: 100%;
11:   max-height: 520px;
12:   min-height: 180px;
13:   margin: 0;
14:   border: 1px solid var(--border-subtle);
15:   border-radius: var(--radius-lg, 8px);
16:   background-color: var(--bg-surface);
17:   color: var(--fg-primary);
18:   overflow: hidden;
19:   user-select: none;
20:   touch-action: none;
21: }
22: 
23: .media-viewport--lightbox {
24:   max-height: 100vh;
25:   height: 100%;
26:   border: none;
27:   border-radius: 0;
28:   background-color: transparent;
29: }
30: 
31: .media-viewport--error {
32:   touch-action: auto;
33:   user-select: text;
34: }
35: 
36: /* Canvas Area */
37: .media-viewport__canvas {
38:   position: relative;
39:   flex: 1 1 auto;
40:   width: 100%;
41:   min-height: 200px;
42:   overflow: hidden;
43:   display: flex;
44:   align-items: center;
45:   justify-content: center;
46:   cursor: grab;
47: }
48: 
49: .media-viewport--lightbox .media-viewport__canvas {
50:   min-height: 0;
51: }
52: 
53: .media-viewport__canvas:active {
54:   cursor: grabbing;
55: }
56: 
57: .media-viewport__canvas--error,
58: .media-viewport__canvas--error:active {
59:   cursor: default;
60: }
61: 
62: /* Image Element */
63: .media-viewport__img {
64:   max-width: 100%;
65:   max-height: 100%;
66:   object-fit: contain;
67:   transform-origin: 0 0;
68:   will-change: transform;
69:   pointer-events: auto;
70:   transition: opacity 0.15s ease-in-out;
71: }
72: 
73: .media-viewport__img--loading {
74:   opacity: 0;
75: }
76: 
77: .media-viewport__img--loaded {
78:   opacity: 1;
79: }
80: 
81: /* Skeleton Placeholder */
82: .media-viewport__skeleton {
83:   position: absolute;
84:   inset: 0;
85:   display: flex;
86:   align-items: center;
87:   justify-content: center;
88:   background: var(--bg-surface-raised);
89:   color: var(--fg-muted);
90:   font-family: var(--font-sans, sans-serif);
91:   font-size: var(--text-sm, 13px);
92:   animation: media-skeleton-pulse 1.5s ease-in-out infinite;
93: }
94: 
95: @keyframes media-skeleton-pulse {
96:   0%, 100% { opacity: 0.6; }
97:   50% { opacity: 1; }
98: }
99: 
```

## `kanban/web/src/editor/media/MediaViewport.css:L124-L150` - Docked static .media-viewport__controls footer bar (no position: absolute)
```
124: /* Controls Bar - docked footer across all viewport widths (KAN-951) */
125: .media-viewport__controls {
126:   position: static;
127:   transform: none;
128:   display: flex;
129:   align-items: center;
130:   flex-wrap: nowrap;
131:   justify-content: center;
132:   width: 100%;
133:   max-width: 100%;
134:   overflow-x: auto;
135:   gap: 6px;
136:   padding: 6px 10px;
137:   box-sizing: border-box;
138:   flex-shrink: 0;
139:   background-color: var(--surface-well, var(--bg-surface-raised));
140:   border-top: 1px solid var(--border-subtle);
141:   border-left: none;
142:   border-right: none;
143:   border-bottom: none;
144:   border-radius: 0;
145:   box-shadow: none;
146:   z-index: 1;
147:   color: var(--fg-primary);
148: }
149: 
150: .media-btn {
```

## `kanban/web/src/editor/media/MediaViewport.css:L190-L206` - Visually clipped .media-alt-badge rule (1px x 1px, clip-path: inset(50%))
```
190: /* Screen-reader-only alt caption (moved off visual diagram canvas in KAN-951) */
191: .media-alt-badge {
192:   position: absolute;
193:   width: 1px;
194:   height: 1px;
195:   padding: 0;
196:   margin: -1px;
197:   overflow: hidden;
198:   clip: rect(0, 0, 0, 0);
199:   clip-path: inset(50%);
200:   white-space: nowrap;
201:   pointer-events: none;
202:   background-color: var(--bg-surface-raised);
203:   border: 1px solid var(--border-subtle);
204:   color: var(--fg-primary);
205: }
206: 
```

## `kanban/web/src/features/docs-center/DocMarkdownViewer.css:L12-L16` - .kb-brand-nowrap non-breaking brand token rule
```
12: .kb-brand-nowrap {
13:   white-space: nowrap;
14:   display: inline;
15: }
16: 
```

## `kanban/web/src/features/docs-center/DocsCenterPage.tsx:L688-L696` - Deduplicated track/subtrack breadcrumb guard
```
688:                 {formatCategoryBadge(chapter.category)}
689:               </span>
690:               <span className="kb-docs-meta-track">{chapter.track}</span>
691:               {chapter.subtrack &&
692:                 chapter.subtrack.trim().toLowerCase() !== chapter.track.trim().toLowerCase() && (
693:                   <span className="kb-docs-meta-subtrack">{chapter.subtrack}</span>
694:                 )}
695:               <span className="kb-docs-meta-audience">{chapter.audience}</span>
696:               <span className="kb-docs-meta-order">
```

## `kanban/web/src/features/docs-center/DocsCenterPage.css:L389-L408` - Vertical stacked .kb-docs-nav-link and full-width title rule
```
389: .kb-docs-nav-link {
390:   display: flex;
391:   flex-direction: column;
392:   align-items: flex-start;
393:   padding: 0.5rem 0.625rem;
394:   border-radius: 6px;
395:   font-size: 0.875rem;
396:   color: var(--fg-secondary);
397:   text-decoration: none;
398:   line-height: 1.35;
399:   gap: 0.25rem;
400: }
401: 
402: .kb-docs-nav-link-text {
403:   width: 100%;
404:   min-width: 0;
405:   overflow-wrap: break-word;
406:   white-space: normal;
407: }
408: 
```
