# Primary Source Excerpts: KAN-924

Programmatically extracted directly from disk on branch `fix/kan924-drift` (`348be2e54`).
Verification: `EXCERPT_MISMATCHES=0`.

## `kanban/web/src/features/drawer/permissions.ts` (`L24-L43`) - canModifyIssueField fail-closed check (requires EDIT/ADMIN capability)

```ts
24: export function canModifyIssueField(
25:   issue: PermissionBearerIssue | null | undefined,
26:   fieldName: string,
27: ): boolean {
28:   if (!issue) return false;
29: 
30:   const canEditByCapability =
31:     Array.isArray(issue.capabilities) &&
32:     (issue.capabilities.includes('EDIT') || issue.capabilities.includes('ADMIN'));
33: 
34:   if (!canEditByCapability) {
35:     return false;
36:   }
37: 
38:   if (Array.isArray(issue.editable_fields)) {
39:     return issue.editable_fields.includes(fieldName);
40:   }
41: 
42:   return true;
43: }
```

## `kanban/web/src/features/drawer/permissions.ts` (`L53-L85`) - hasIssuePermission fail-closed check + VIEWER read alias

```ts
53: export function hasIssuePermission(
54:   issue: PermissionBearerIssue | null | undefined,
55:   permissionKey: string,
56: ): boolean {
57:   if (!issue) return false;
58: 
59:   if (Array.isArray(issue.issue_permissions)) {
60:     return issue.issue_permissions.includes(permissionKey);
61:   }
62: 
63:   if (Array.isArray(issue.capabilities)) {
64:     if (issue.capabilities.includes('ADMIN')) return true;
65:     if (permissionKey === 'issue:view' || permissionKey.startsWith('field:view')) {
66:       return (
67:         issue.capabilities.includes('VIEW') ||
68:         issue.capabilities.includes('VIEWER') ||
69:         issue.capabilities.includes('EDIT')
70:       );
71:     }
72:     if (permissionKey === 'issue:comment') {
73:       return issue.capabilities.includes('COMMENT') || issue.capabilities.includes('EDIT');
74:     }
75:     if (permissionKey === 'issue:transition') {
76:       return issue.capabilities.includes('TRANSITION') || issue.capabilities.includes('EDIT');
77:     }
78:     if (permissionKey === 'issue:delete') {
79:       return issue.capabilities.includes('DELETE') || issue.capabilities.includes('ADMIN');
80:     }
81:     return issue.capabilities.includes('EDIT');
82:   }
83: 
84:   return false;
85: }
```

## `kanban/web/src/features/drawer/IssueHeader.tsx` (`L55-L68`) - IssueHeader defaults missing capabilities to [] and delegates through hasIssuePermission

```tsx
55:   const slots = useIssueSurfaceSlots();
56:   const priorityKey = getPriorityEmojiKey(issue.priority?.slug);
57: 
58:   const capabilities = currentUserCapabilities ?? issue.capabilities ?? [];
59:   const canTransition = hasIssuePermission(
60:     Array.isArray(currentUserCapabilities)
61:       ? { ...issue, issue_permissions: undefined, capabilities }
62:       : { ...issue, capabilities },
63:     'issue:transition',
64:   );
65: 
66:   const availableStates = useMemo(() => {
67:     if (projectStates && projectStates.length > 0) {
68:       const list = [...projectStates];
```

## `kanban/web/src/features/drawer/IssueHeader.tsx` (`L214-L241`) - IssueHeader renders static header-state-badge when !canTransition

```tsx
214:       {canTransition ? (
215:         <div className="issue-header__state-control">
216:           <StateBadge
217:             state={activeHeaderState}
218:             showLabel={false}
219:             testId="header-state-emoji-badge"
220:           />
221:           <select
222:             data-testid="header-state-select"
223:             className="header-state-select"
224:             aria-label="Workflow State"
225:             value={issue.state?.id ?? ''}
226:             disabled={isTransitioning}
227:             onChange={(e) => {
228:               void handleStateSelect(e.target.value);
229:             }}
230:           >
231:             {availableStates.map((s) => (
232:               <option key={s.id} value={s.id}>
233:                 {s.emoji?.trim() ? `${s.emoji.trim()} ${s.name}` : s.name}
234:               </option>
235:             ))}
236:           </select>
237:         </div>
238:       ) : (
239:         <StateBadge state={activeHeaderState} testId="header-state-badge" />
240:       )}
241:       {transitionError && (
```

## `kanban/web/src/features/drawer/IssueSurface.tsx` (`L263-L270`) - normalizeIssueDetail requires Array.isArray(candidate.capabilities)

```tsx
263:     candidate.project_key &&
264:     candidate.object_id &&
265:     candidate.etag &&
266:     Array.isArray(candidate.capabilities)
267:   ) {
268:     return candidate;
269:   }
270:   const keyStr = typeof candidate.key === 'string' ? candidate.key : '';
```

## `kanban/web/src/features/drawer/IssueSurface.tsx` (`L297-L304`) - normalizeIssueDetail defaults missing capabilities to []

```tsx
297:     object_id: candidate.object_id ?? rawId,
298:     etag: candidate.etag ?? rawSha,
299:     label_ids: derivedLabelIds,
300:     capabilities: candidate.capabilities ?? [],
301:   };
302: }
303: 
304: export interface IssueSurfaceRootProps {
```

## `kanban/web/src/features/drawer/IssueSurface.tsx` (`L1314-L1320`) - IssueSurface derives canTransition, canEdit, canComment, canAssign from evaluators

```tsx
1314: 
1315:     const canTransition = hasIssuePermission(currentIssue, 'issue:transition');
1316:     const canEdit = canModifyIssueField(currentIssue, 'description');
1317:     const canComment = hasIssuePermission(currentIssue, 'issue:comment');
1318:     const canAssign = canModifyIssueField(currentIssue, 'assignees');
1319: 
1320:     const headerStates = (() => {
```

## `kanban/web/src/features/drawer/IssueSurface.tsx` (`L2013-L2024`) - IssueSurface renders IssueHeader without fabricated currentUserCapabilities bypass

```tsx
2013:         ) : (
2014:           <IssueHeader
2015:             issue={currentIssue}
2016:             mode={mode}
2017:             onClose={handleClose}
2018:             toggleFullScreen={handleToggleFullScreen}
2019:             projectStates={projectStates}
2020:             onStateChange={handleHeaderStateChange}
2021:             canClearVetoLock={isHumanUser && canTransition}
2022:             onClearVetoLock={() => {
2023:               setIsClearVetoModalOpen(true);
2024:             }}
```

## `kanban/web/src/features/drawer/SummaryField.tsx` (`L204-L212`) - SummaryField gates edit button on canModifyIssueField(issue, 'summary')

```tsx
204:           <span className="summary-field__display-text">{issue.summary}</span>
205:           {canModifyIssueField(issue, 'summary') && (
206:             <button
207:               ref={editButtonRef}
208:               type="button"
209:               className="summary__edit"
210:               aria-label="Edit summary"
211:               onClick={() => {
212:                 setDraftText(issue.summary);
```

## `kanban/web/src/features/activity/ActivitySection.tsx` (`L729-L746`) - ActivitySection gates CommentComposer on hasIssuePermission(issue, 'issue:comment')

```tsx
729:       {/* Comment Composer or Read-Only Banner */}
730:       {!issue.archived_at && hasIssuePermission(issue, 'issue:comment') ? (
731:         <CommentComposer
732:           issueKey={issueKey}
733:           issueId={issue.id ?? issue.object_id}
734:           projectKey={projectKey}
735:           onSuccess={handleRefresh}
736:         />
737:       ) : (
738:         <div
739:           className="activity-section__readonly-banner"
740:           role="status"
741:           data-testid="activity-readonly-banner"
742:         >
743:           {issue.archived_at
744:             ? 'This work item is archived. Comments and attachments are read-only.'
745:             : 'You have read-only access and cannot post comments on this work item.'}
746:         </div>
```
