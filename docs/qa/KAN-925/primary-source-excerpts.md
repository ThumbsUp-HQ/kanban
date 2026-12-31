# KAN-925 Primary Source Excerpts

Key fail-closed permission guards across the four audited files (`<85` lines).

## 1. `kanban/web/src/features/drawer/permissions.ts` (L23-L43)

```ts
export function canModifyIssueField(
  issue: PermissionBearerIssue | null | undefined,
  fieldName: string,
): boolean {
  if (!issue) return false;

  const canEditByCapability =
    Array.isArray(issue.capabilities) &&
    (issue.capabilities.includes('EDIT') || issue.capabilities.includes('ADMIN'));

  if (!canEditByCapability) {
    return false;
  }

  if (Array.isArray(issue.editable_fields)) {
    return issue.editable_fields.includes(fieldName);
  }

  return true;
}
```

## 2. `kanban/web/src/features/drawer-rail/PropertiesRail.tsx` (L137-L156)

```ts
  const capabilities = Array.isArray(currentIssue.capabilities) ? currentIssue.capabilities : [];
  const normalizedIssue = { ...currentIssue, capabilities };
  const canTransition = Array.isArray(normalizedIssue.issue_permissions)
    ? hasIssuePermission(normalizedIssue, 'issue:transition')
    : hasIssuePermission(normalizedIssue, 'issue:transition') ||
      canModifyIssueField(normalizedIssue, 'state');
  const isAdmin = capabilities.includes('ADMIN');
  const canEditPriority = canModifyIssueField(normalizedIssue, 'priority');
  const canEditAssignees = canModifyIssueField(normalizedIssue, 'assignees');
  const canEditDatesCycles =
    canModifyIssueField(normalizedIssue, 'dates') ||
    canModifyIssueField(normalizedIssue, 'cycle_id') ||
    canModifyIssueField(normalizedIssue, 'modules');
  const canEditParentLabels =
    canModifyIssueField(normalizedIssue, 'parent_id') ||
    canModifyIssueField(normalizedIssue, 'label_ids');
  const isIssueEditLocked =
    Boolean(currentIssue.archived_at) || Boolean(currentIssue.pending_gate);
  const canEditCustomFields =
    canModifyIssueField(normalizedIssue, 'custom_fields') && !isIssueEditLocked;
```

Read-only DOM branches: `!canTransition` renders `data-testid="prop-state-readonly"` (L542-L550), `!canEditPriority` renders `data-testid="prop-priority-readonly"` (L589-L597), `!canEditAssignees && !hasAssignees` renders `data-testid="prop-assignees-readonly"` (L603-L617), and `!canEditDatesCycles` renders static text spans (L641-L712). Mutations route through `runIfAllowed` (L95-L101, L318-L466).

## 3. `kanban/web/src/features/drawer-actions/IssueOverflowMenu.tsx` (L42-L46)

```ts
  const capabilities = Array.isArray(issue.capabilities) ? issue.capabilities : [];
  const normalizedIssue = { ...issue, capabilities };
  const canCopy = hasIssuePermission(normalizedIssue, 'issue:copy');
  const canArchive = hasIssuePermission(normalizedIssue, 'issue:archive');
  const canDelete = hasIssuePermission(normalizedIssue, 'issue:delete');
```

Menu items gate on `canCopy` (L155), `canArchive` (L193, plus `handleArchiveClick` L120-L129), and `canDelete` (L215). Modals gate on `canCopy && copyDialogOpen` (L238) and `canDelete && deleteModalOpen` (L245).

## 4. `kanban/web/src/features/drawer-actions/LinkGraphAction.tsx` (L61-L62)

```ts
  const capabilities = Array.isArray(issue.capabilities) ? issue.capabilities : [];
  const canEdit = hasIssuePermission({ ...issue, capabilities }, 'issue:link');
```

Mutation guards enforce `!canEdit` in `addLinkMutation` (L132), `deleteLinkMutation` (L155), and `handleAddLinkSubmit` (L183); delete button (L280) and add-link form (L339) render only when `canEdit`.
