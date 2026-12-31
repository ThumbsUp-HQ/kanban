# KAN-919 Primary-Source Verbatim Excerpts (Line-Numbered)
## a) `kanban/web/src/api/realtime.ts` (`SSE_EVENT_NAMES` & `bindQueryInvalidation`)
```ts
51:   'comment.created',
52:   'comment.updated',
53:   'comment.deleted',
54:   'link.created',
55:   'link.deleted',
60:   'workflow.gate.dispatch',
61:   'workflow.gate.pending',
62:   'workflow.gate.approved',
63:   'workflow.gate.rejected',
64:   'workflow.gate.timed_out',
65:   'workflow.gate.cancelled',
66:   'workflow.gate.vetoed',
67:   'workflow.gate.started',
68:   'workflow.gate.completed',
69:   'workflow.gate.failed',
70:   'gate.updated',
71:   'gate.pending',
72:   'gate.approved',
73:   'gate.rejected',
74:   'gate.timed_out',
75:   'gate.cancelled',
76:   'gate.vetoed',
77:   'gate.failed',
1116:       event.type === 'comment.created' ||
1137:       dispatchIssueUpdated(event);
1142:     if (event.type === 'link.created' || event.type === 'link.deleted') {
1162:       dispatchIssueUpdated(event);
1193:       event.type.startsWith('workflow.gate.') ||
1205:       dispatchIssueUpdated(event);
```
## b) `kanban/web/src/features/views/viewRegistry.tsx` (`project_key` filter & refresh lock)
```tsx
282:   const eventProjectKey =
283:     readStringProp(detail, 'project_key', 'projectKey') ??
284:     readStringProp(payload, 'project_key', 'projectKey');
285:   return eventProjectKey === projectKey;
713:     let isRefreshing = false;
714:     let pendingRefresh = false;
753:       if (isRefreshing) {
754:         pendingRefresh = true;
755:         return;
756:       }
757:       isRefreshing = true;
804:           isRefreshing = false;
805:           if (active && !unmountController.signal.aborted && pendingRefresh) {
806:             pendingRefresh = false;
807:             refreshLive();
812:     const handleIssueUpdated = (event: Event): void => {
813:       if (!shouldProcessIssueUpdatedEvent(event, projectKey)) {
814:         return;
822:         pendingStatePatchesRef.current.set(patch.issueKey, {
834:       refreshLive();
```
## c) `kanban/web/src/features/gates/useGateRealtimeSync.ts` (`resolveSyncedState`)
```ts
106:     if (matched) {
107:       const resolvedName = matched.name ?? fallbackName ?? '';
108:       return {
109:         id: matched.id,
110:         name: resolvedName,
111:         group: (matched.group ?? inferStateGroup(resolvedName || matched.id)) as StateGroup,
112:         color_hex: matched.color_hex ?? null,
113:       };
114:     }
```
## d) `kanban/web/src/features/gates/__tests__/useGateRealtimeSync.test.tsx` (`DEGEN` isolation)
```tsx
1112:     it('ignores foreign project_key events and triggers zero refetches of the DEGEN board', async () => {
1156:         <IssuesWorkspaceRoute
1157:           projectKey="DEGEN"
1169:         { issue_key: 'OTHER-1', project_key: 'OTHER', topic: 'issue.updated' },
1183:           const ev = new CustomEvent('kb:issue-updated', { detail });
1184:           expect(shouldProcessIssueUpdatedEvent(ev, 'DEGEN')).toBe(false);
1185:           window.dispatchEvent(ev);
1194:       expect(issuesFetchCount).toBe(1);
1195:       const degenCached = queryClient.getQueryData<IssueItem[]>(qk.issues('DEGEN', {}));
1196:       expect(degenCached?.[0]?.state.id).toBe('s-backlog');
1197:       expect(screen.getByLabelText('Backlog lane, 1 issues')).toBeDefined();
1198:       expect(screen.getByLabelText('Done lane, 0 issues')).toBeDefined();
```
