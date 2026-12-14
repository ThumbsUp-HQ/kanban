# UI/UX Specialist Gate Review - KAN-814

- **Ticket:** `KAN-814` (`[SEC-PUBSHR-006] Unscrubbed Editable Custom Field Values Bypass show_attachments and Metadata Scrubbing`, `CWE-200`)
- **Merged Commit (`main`):** `c6375923180d819de12d17f269810482e164ffa2` (HEAD `f280adbb354d1d4dfed5d53b3c654ada484482c9`)
- **Specialist Reviewer:** `ux-architect` (ArchitectUX)
- **Review Scope:** Anonymous Public Share (`/share/:token/*`) Board, List, Table, Calendar, Timeline, and Issue Detail Drawer Custom Field Rendering Compatibility, Policy-Gated Attachment/Principal Degradation, and Zero Frontend Regression Audit
- **Verdict:** **APPROVED**

---

## 1. Files & Artifacts Audited Directly from Disk

1. `kanban/api/v1/schemas/public_share.py` (lines 1-520)
2. `kanban/services/public_share_service.py` (lines 1-775, 1810-1920)
3. `kanban/custom_fields/output_formats.py` (lines 36-121)
4. `kanban/tests/api/test_sec_pubshr_006.py` (via `docs/qa/KAN-814/git-diff.patch`, lines 399-1756)
5. `docs/qa/KAN-814/git-diff.patch` (lines 1-1756)
6. `docs/qa/KAN-814/contract-sample.json` (lines 1-122)
7. `kanban/web/src/features/public-share/PublicShareShellRoute.tsx` (lines 1-1165)
8. `kanban/web/src/features/public-share/PublicIssueDrawer.tsx` (lines 1-623)
9. `kanban/web/src/features/public-share/PublicIssueDrawer.css` (lines 1-350)
10. `kanban/web/src/features/public-share/publicShareApi.ts` (lines 1-735)
11. `kanban/web/src/features/public-share/__tests__/PublicShareShellRoute.test.tsx` (lines 1-1284)

---

## 2. Public Share Custom Field DTO & Multi-View Rendering Compatibility Audit

### 2.1 Wire Contract Parity (`PublicShareCustomFieldValue`)
- **Backend Schema Allowlist:** `kanban/api/v1/schemas/public_share.py` (lines 386-478) replaces `PublicShareCustomFieldValue.value: Any` with `PublicCustomFieldValueType` (`str | int | float | bool | None`, flat `dict[str, PublicCustomFieldPrimitive]` up to `MAX_PUBLIC_CUSTOM_FIELD_DICT_KEYS = 32` keys of `1..128` chars, or 1-level `list[PublicCustomFieldPrimitive | PublicCustomFieldSafeDict]` up to `MAX_PUBLIC_CUSTOM_FIELD_LIST_ITEMS = 64` items, with strings bounded to `MAX_PUBLIC_CUSTOM_FIELD_STRING_LEN = 16384` and finite floats only).
- **Frontend Client Contract Alignment:** `kanban/web/src/features/public-share/publicShareApi.ts` (`PublicShareCustomFieldValue`, lines 322-327) types `{ slug: string; name: string; output_format: string; value: unknown }` on `PublicShareIssueSummary.custom_fields` (line 346). Every sanitized value emitted by `_hydrate_public_issues` (`kanban/services/public_share_service.py`, lines 1846-1885) is standard JSON conforming to `PublicShareCustomFieldValue` on both `GET /api/v1/public/shares/:token/issues` (`fetchPublicShareIssues`, `publicShareApi.ts`, lines 629-642) and `GET /api/v1/public/shares/:token/issues/:issueKey` (`fetchPublicShareIssue`, lines 644-653).

### 2.2 Board, List, Table, Calendar, Timeline, and Saved Views (`/share/:token/*`)
- **Consistent List-to-Drawer Prehydration:** `PublicShareShellRoute.tsx` fetches `issues` once per issue-bearing view (`lines 305-333`) and renders read-only cards/rows across Board (`renderBoardView` + `renderIssueCardMeta`, `lines 464-545`), List (`renderListView`, `lines 547-625`), Table (`renderTableView`, `lines 627-690`), Calendar (`renderCalendarView`, `lines 692-795`), Timeline (`renderTimelineView`, `lines 797-828`), and Saved Views (`renderSavedViewsView`, `lines 1042-1084`).
- Board cards, List rows, and Table cells display built-in `issue.priority`, `issue.labels`, `issue.due_date` (when `policy.show_fields` is `true`) and `issue.assignees` (when `policy.show_assignees` is `true`), while client-side search (`filteredIssues`, `lines 424-436`) filters strictly on `issue.key`, `issue.summary`, and `issue.state.id`.
- When a viewer clicks an issue card/row (`openPeek(issue.key)` -> `?peek=ISSUE-KEY`), `PublicShareShellRoute.tsx` (`lines 438-441`, `1153-1162`) passes `peekInitialIssue` from the `GET .../issues` cache directly into `<PublicIssueDrawer initialIssue={peekInitialIssue} />`. Because `_hydrate_public_issues` sanitizes `custom_fields` identically for both list and detail endpoints (`kanban/services/public_share_service.py`, lines 1870-1884), `PublicIssueDrawer` never flashes unscrubbed custom field data on initial mount prior to `fetchPublicShareIssue` resolving.

### 2.3 Seamless Rendering of All Legitimate Editable Custom Field Display Types in `PublicIssueDrawer`
Inside `PublicIssueDrawer.tsx` (`lines 534-614`), the `Properties` rail section (`data-testid="public-drawer-section-fields"`) mounts only when `policy.show_fields === true` and renders each `cf` in `issue.custom_fields` (`lines 598-611`):
- **`text` & `markdown` (`markdown_snippet`):** Normalized strings pass `typeof cf.value === 'string'` (`line 604`) and render via `String(cf.value)` as escaped React text nodes inside `<dd>` (zero `dangerouslySetInnerHTML` XSS surface). When `show_attachments=true`, inline references and external URLs remain intact (`test_sec_pubshr_006.py`, lines 716-718, 756-757).
- **`number`:** Finite `int` and `float` values pass `typeof cf.value === 'number'` (`line 605`) and render via `String(cf.value)` (for example, `13.5` -> `"13.5"`).
- **`boolean`:** Boolean values pass `typeof cf.value === 'boolean'` (`line 606`) and render `"true"` or `"false"`.
- **`date`:** ISO date strings (`"2026-12-20"`) pass `typeof cf.value === 'string'` and render cleanly as `"2026-12-20"`.
- **`url`:** Authorized external HTTP(S) URLs (`"https://docs.thumbsup.dev/runbooks/deploy"`) remain intact and render via `String(cf.value)`.
- **`select` & `multi_select`:** Scalar option slugs (`"prod"`) render via `String(cf.value)`; multi-select arrays (`["api", "auth"]`) and structured option dictionaries (`{"value": "high", "label": "High", "color_token": "danger"}`) render deterministically via `JSON.stringify(cf.value)` (`line 608`, matching the existing object custom-field test contract in `PublicShareShellRoute.test.tsx`, `line 690`).
- **Scrubbed `user` / Principal Display Values (`show_assignees=true`):** `_sanitize_cf_dict` (`kanban/services/public_share_service.py`, lines 698-732) strips all private/credential keys (`email`, `principal_id`, `user_id`, `password_hash`, `oauth_subject`, `ldap_dn`, `totp_secret`, `recovery_codes`, `token`, `secret`, `api_key`, `session_id`) and retains strictly `_PUBLIC_USER_DICT_KEYS` (`display_name`, `name`, `kind`, `avatar_url`, `initials`, `color_token`, with `avatar_url` also scrubbed if it points to `/api/v1/attachments/...` while `show_attachments=false`), rendering safely in `PublicIssueDrawer` without PII or internal UUID leakage (`docs/qa/KAN-814/contract-sample.json`, lines 72-108).

---

## 3. Clean Degradation of Scrubbed Attachments, Emails, Malformed JSONB, and Omitted Principal Fields

1. **Scrubbed Attachment Placeholders (`show_attachments=false`):**
   - `_scrub_public_cf_string` (`kanban/services/public_share_service.py`, lines 659-670) runs `strip_inline_attachments` and `_strip_http_attachment_urls` across scalar strings, list items, and dictionary values.
   - Prose fields containing mixed text and attachment embeds retain readable text and safe external links (`"Keep https://example.org/ok   bare "`, `docs/qa/KAN-814/contract-sample.json`, lines 28-33).
   - Pure attachment `url` fields (`attachment://att_<uuid>` or `https://.../api/v1/attachments/...`) scrub to `""` (`lines 35-45`), rendering an empty `<dd>` text node in `PublicIssueDrawer.tsx` (`line 607`) rather than broken `<img>` tags, dead `/api/v1/attachments/` links, or runtime exceptions.
   - `PublicIssueDrawer.tsx` (`lines 258-272`) gates `attachmentIds` strictly on `if (!policy.show_attachments) return [];`, preventing any dangling attachment links in `public-drawer-section-attachments`.
2. **Email & Secret Token Scrubbing:**
   - Inline emails and secret tokens inside free-text custom fields are replaced with explicit `"[REDACTED:EMAIL]"` / `scrub_text` markers (`kanban/services/public_share_service.py`, lines 661-664; `contract-sample.json`, lines 62-67), giving viewers clear visual indication of intentional redaction.
3. **Omitted Principal Custom Fields (`show_assignees=false`):**
   - User/member/person/principal/assignee custom fields (`_USER_CUSTOM_FIELD_FORMATS`, lines 599-612) and principal-bearing dicts/lists (`_is_principal_dict`, lines 672-682) return `_OMIT_CUSTOM_FIELD` when `policy.show_assignees` is `False` (or when stripping private keys leaves an empty principal object even when `show_assignees=True`, `lines 730-731`, `765-766`) and are omitted from `custom_fields` (`lines 1875-1876`).
   - Because `PublicIssueDrawer.tsx` iterates `issue.custom_fields.map((cf) => ...)` keyed by `cf.slug` (`lines 598-611`), omitted principal fields simply do not mount a `.kb-public-drawer__dl-row`, producing zero empty label rows, zero `undefined` placeholders, and zero React key warnings.
4. **Resilience Against Malformed or Oversized DB `value_json` (Zero HTTP 500s / Zero Client Crashes):**
   - Non-finite floats (`NaN`, `Infinity`) and unexpected non-primitive values coerce safely to `None` (`null` on wire -> rendered as `'None'` in `PublicIssueDrawer.tsx`, `lines 602-603`), nested containers are pruned to flat bounded structures, and strings/lists/dicts are capped at `16384` chars / `64` items / `32` keys (`kanban/services/public_share_service.py`, lines 685-770), preventing both FastAPI response `ValidationError` 500s and browser `JSON.stringify` / DOM hangs.

---

## 4. UI Component & Style Non-Regression Verification

- Inspection of `docs/qa/KAN-814/git-diff.patch` (lines 1-1756) confirms **zero files under `kanban/web/` were modified**.
- All changes are strictly isolated to backend public share DTO validation (`kanban/api/v1/schemas/public_share.py`), public share custom field scrubbing (`kanban/services/public_share_service.py`), and comprehensive positive/negative/RLS/concurrency tests (`kanban/tests/api/test_sec_pubshr_006.py`).
- *Non-Blocking Future UX Polish Note:* `PublicIssueDrawer.tsx` (`lines 601-609`) currently renders empty string `""` as an empty `<dd>` (unlike `null`, which renders `'None'`) and formats array/dict custom fields via `JSON.stringify(cf.value)`. A future optional UI polish pass could format `""` as `'None'`, render `multi_select` arrays / `user` `display_name` objects as human-readable chips, and add `overflow-wrap: anywhere` on `.kb-public-drawer__dl-row dd` (`PublicIssueDrawer.css`, lines 331-335). None of these affect `KAN-814` functional correctness, security, or backwards compatibility.

---

## 5. Final Gate Decision

**Verdict: `APPROVED`**

Commit `c6375923180d819de12d17f269810482e164ffa2` (HEAD `f280adbb354d1d4dfed5d53b3c654ada484482c9`) closes `SEC-PUBSHR-006` (`CWE-200`) by enforcing bounded allowlist validation and policy-aware attachment/principal/secret scrubbing on editable custom fields across all `/api/v1/public/shares/{token}/issues*` responses, while preserving 100% frontend DTO compatibility and clean, crash-free UX across `/share/:token` board, list, table, and issue detail drawer views.
