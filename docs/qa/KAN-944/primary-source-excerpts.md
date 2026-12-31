# Primary Source Excerpts - KAN-944

## 1. `kanban/web/src/components/emoji/emojiRegistry.ts`
- `access.defaultHint`:
  `'Scope summary for the current project + counts of Users, Groups, 🤖 Agents, and 🔒 Deny rules; click opens full Access Inspector.'`
- `priorityLow.glyph`: `'💤'` (updated from `'🔽'`)
- `gatePending.defaultHint`:
  `'Live elapsed timer, active workflow hook name, harness (codex exec -s read-only - / gemini), and read-only repo mount status.'`
- `sparkle.defaultHint`:
  `'Active FIM provider/model, active project RLS context scope, and shortcut hint (Right-Click or Tab to accept).'`
- `stickyPromotion.defaultHint`:
  `'Explains why the Sticky exceeded complexity heuristics (length and heading thresholds) + 1-click Promote to Doc action.'`
- `externalMedia.defaultHint`:
  `'Proxied anonymously via 👍kanban Media Shield'`
- `securityLemma.defaultHint`:
  `'Displays discharged formal bit-vector proofs (QF_BV security lemmas), theorem verdict, delegation depth, and cryptographic spec-tree SHA-256 digest.'`

## 2. `kanban/web/src/features/workflows/TransitionRuleCard.tsx`
```tsx
<div
  className="transition-arrow-connector"
  role="group"
  aria-label={`Transition from ${fromLabel} to ${toLabel} with ${activeCount} active hook${activeCount === 1 ? '' : 's'}`}
>
  <span className="transition-arrow-line" aria-hidden="true" />
  <span
    className="active-hooks-badge"
    data-testid="active-hooks-count"
    aria-label={`${activeCount} active hook${activeCount === 1 ? '' : 's'}`}
  >
    {activeCount} Active Hook{activeCount === 1 ? '' : 's'}
  </span>
  <span className="transition-arrow-line" aria-hidden="true" />
  <svg
    className="transition-arrow-chevron"
    width="12"
    height="12"
    viewBox="0 0 12 12"
    fill="none"
    aria-hidden="true"
    focusable="false"
  >
    <path d="M4 2L8 6L4 10" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" />
  </svg>
</div>
```

## 3. `kanban/web/src/features/admin/LinkAuditorStudio.tsx`
```tsx
export function resolveReasonInfo(reason: string): {
  label: string;
  description?: string;
  badgeClass: string;
} {
  if (reason in REASON_DESCRIPTIONS) {
    return REASON_DESCRIPTIONS[reason as InvalidLinkReason];
  }
  return { label: reason, badgeClass: 'badge-warning' };
}
```
Inspect drawer renders:
```tsx
<div className="inspect-reason-stack">
  <span
    className={`reason-badge ${inspectReasonInfo.badgeClass}`}
    data-testid="inspect-reason-label"
  >
    {inspectReasonInfo.label}
  </span>
  <code className="reason-code-chip" data-testid="inspect-reason-code">
    {inspectingRecord.reason}
  </code>
</div>
```
CSS (`.reason-code-chip`) uses `font-size: var(--type-code-chip, 0.75rem); color: var(--fg-muted, #8b949e);`.
