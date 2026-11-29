# Reality Checker Forensic QA Gate Report - KAN-561

- **Ticket:** `KAN-561` (`[KB-DONE-COMMENT-AND-SVG-UPLOAD]`)
- **Worktree Audited (Read-Only):** `/home/adamoutler/.gemini/antigravity-cli/worktrees/9e0717fe-81d4-4260-b1a8-c35c5f951afb/subagent-Wave-A-Engineer-for-KAN-561-Done-Comment---SVG-Upload-self-29e510dc`
- **Audit Mode:** Passive Clean-Room Forensic Verification (Read-Only)
- **Specialist Gates Checked:**
  - `docs/qa/KAN-561/api-specialist-review.md`: `Verdict: APPROVED` (Backend Architect)
  - `docs/qa/KAN-561/ui-specialist-review.md`: `Verdict: APPROVED` (UI Designer)
- **Grade:** A
- **Verdict:** READY

---

## 1. Forensic Verification Summary

All modified backend modules, Caddy configuration, frontend React/TypeScript components, CSS layout/contrast remediations, automated test logs, static checks, and 5 Playwright screenshots in `docs/qa/KAN-561/` were independently verified on disk. Commenting and sanitized `.svg` uploads now work on non-archived `Done` issues across split-pane, drawer, and mobile/tablet views, while preserving strict RBAC, archived read-only enforcement (`409 ISSUE_ARCHIVED`), hardened SVG sanitization, and sandbox CSP protections.

---

## 2. Backend & Security Invariant Verification

1. **Attachment Upload ACLs, Pre-Stream Defense, & Key Custody (`kanban/api/v1/attachments.py`):**
   - `get_attachment_service` (`lines 76-86`) restricts the all-zero HMAC fallback strictly to `PYTEST_CURRENT_TEST` and fails closed with HTTP 500 `KEY_MATERIAL_UNAVAILABLE` otherwise.
   - `_verify_project_upload_precheck` (`lines 204-236`, invoked at `line 345` before `_read_stream_payload`) enforces project-level `Capability.COMMENT | Capability.EDIT` and `{issue:comment, field:attach_files}` prior to buffering up to `MAX_ATTACHMENT_BYTES = 26_214_400`.
   - `_verify_upload_permissions` (`lines 239-327`): when `issue_id` is present, validates `Capability.VIEW` (`404` anti-enumeration) before `obj.archived_at is not None` (`409 ISSUE_ARCHIVED`), then allows `(Capability.COMMENT and issue:comment)` or `(Capability.EDIT and field:attach_files)` using `object_id=target_issue_id`, enabling commenting users to attach media on `Done` issues without requiring `EDIT` or an `IssueLease`. Project-level uploads without `issue_id` continue requiring `EDIT` and `field:attach_files`.

2. **SVG Sniffing, Sanitization, Serving Shield, & CSP (`sniff.py`, `raster.py`, `svg_sanitizer.py`, `headers.py`, `deploy/caddy/Caddyfile`):**
   - `kanban/attachments/sniff.py` (`lines 93-132`, `142-205`): `_strip_svg_preamble` safely strips BOM, whitespace, `<?xml ... ?>`, comments, and benign `<!DOCTYPE svg ...>` inside `_SVG_PREAMBLE_LIMIT = 4096` while immediately rejecting `<!doctype html` / `<html` vectors; `_SVG_RELAXED_DECLARED_TYPES` applies strictly when detected as `image/svg+xml` with a `.svg` extension.
   - `kanban/content/svg_sanitizer.py` & `kanban/attachments/raster.py`: `_decode_and_guard_input` rejects UTF-16 lone surrogates (`SURROGATE_MIN..SURROGATE_MAX`) and non-UTF-8 BOMs within `DEFAULT_MAX_SVG_BYTES` (2 MiB); `_parse_and_validate_xml_root` rejects `<!ENTITY`, internal DTD subsets (`<!DOCTYPE ... [...`), and non-`<?xml` PIs before `defusedxml.ElementTree.fromstring(..., forbid_dtd=True, forbid_entities=True, forbid_external=True)`; `_decode_css_escapes` normalizes CSS hex/char escapes before checking `_FORBIDDEN_CSS_TOKENS` and `url(...)`.
   - `kanban/api/v1/attachments.py` (`lines 451-458`, `537-544`): both `/attachments/{attachment_id}` and `/attachments/{attachment_id}/content` serve `image/svg+xml` with `Content-Security-Policy: default-src 'none'; sandbox`, `Vary: Sec-Fetch-Dest`, `X-Content-Type-Options: nosniff`, `Cross-Origin-Resource-Policy: same-origin`, and `inline` disposition ONLY when `Sec-Fetch-Dest: image` and `download != "1"`.
   - `kanban/security/headers.py:35, 359-368` and `deploy/caddy/Caddyfile:13` preserve valid W3C CSP3 `img-src 'self' blob: data:;` (required by `test_security_headers.py` / `KANBA-164..170` so browsers do not reject `data:` scheme sources) while switching Caddy's CSP header to `?Content-Security-Policy` so upstream SVG `Content-Security-Policy: default-src 'none'; sandbox` is preserved and `SafeMarkdownPreview.tsx` routes fenced SVG blocks through `createSafeSvgBlobUrl()`.

3. **Done-State Comments, Archived Guard, & Lease Cleanup (`comments.py`, `issues.py`, `async_gate.py`):**
   - `kanban/services/issues.py:759-769` and `kanban/services/comments.py:274` pass `object_id=issue.id` to `evaluate_granular_permissions`.
   - `_ensure_issue_not_archived` (`comments.py:246-255`) blocks comment/reaction mutations on archived issues with `409 ISSUE_ARCHIVED` while permitting them on `Done` (`completed`) issues.
   - `GateCoordinator.record_decision` (`kanban/workflows/async_gate.py:830-846`) calls `release_issue_lease` prior to updating `issue.state_id` when entering a `completed` state group.

---

## 3. Frontend & Visual Screenshot Verification

1. **Split-Pane Slots, `?peek=` Persistence, Upload Transport, & Permissions (`AppShell.tsx`, `slots.tsx`, `viewRegistry.tsx`, `ActivitySection.tsx`, `CommentComposer.tsx`, `autoConvertPaste.ts`, `MediaViewport.tsx`):**
   - `AppShell.tsx:402-418` wraps `<main id="main">` and `#kb-surface-host` inside `IssueSurfaceSlotsContext.Provider`.
   - `viewRegistry.tsx:1281-1414` preserves `?peek=<KEY>` for valid `Done` items filtered out of the active list via `issues` / `qk.issue` / remote fallback (`isValidPeekOutsideFilter`) and renders `.issues-hidden-peek-banner` with high-contrast `.issues-hidden-peek-banner__btn` (`filterBulk.css:1105-1114`).
   - `ActivitySection.tsx:337-354` gates `CommentComposer` on `!issue.archived_at && hasIssuePermission(issue, 'issue:comment')`, displaying `data-testid="activity-readonly-banner"` when archived or lacking permission.
   - `autoConvertPaste.ts:67-95` routes uploads through `apiFetch` with `FormData` and optional `issue_id`, normalizing `attachment://att_<id>`. `CommentComposer.tsx` supports preview-tab attachment upload, `aria-live="polite"` upload lock (`comment-upload-status`), drag-over styling, standalone `<svg>` text paste upload (`isStandaloneSvgXml`), dismissible `role="alert"` banners (`44px` touch target on mobile/coarse pointers in `activity.css:794-797`), and zero JSX `style={{...}}` attributes.

2. **Playwright Visual Verification (All 5 Screenshots in `docs/qa/KAN-561/screenshots/`):**
   - `desktop-split-done-svg-light-1440x900.png` and `desktop-split-done-svg-dark-1440x900.png`: Both light and dark themes show `[1]` the Done peek banner with crisp `Show all states` button contrast, `[2]` inline `.svg` rendering inside `<MediaViewport>` (`Alt: architecture.svg`, zoom/polarity/download/expand controls), and `[3]` active `CommentComposer` simultaneously inside `1440x900` with independent split-pane scroll containers (`listTable.css:864-887`).
   - `desktop-drawer-done-svg-light-1440x900.png`: Board drawer renders `Done` ticket `KAN-561`, inline `.svg` attachment in the comment feed, and active `CommentComposer` below.
   - `tablet-768x1024.png` and `mobile-390x844.png`: Responsive layouts wrap drawer metadata, `Activity` tabs, inline `.svg` `<MediaViewport>`, and `CommentComposer` cleanly with zero horizontal overflow or clipping.

---

## 4. Test & Static Check Evidence (`docs/qa/KAN-561/`)

- **`docs/qa/KAN-561/unit-test-results.txt`:**
  - Backend Pytest + Coverage: `145 passed in 99.36s` (`attachments.py` `95%`, `raster.py` `95%`, `sniff.py` `97%`, `svg_sanitizer.py` `96%`, `headers.py` `98%`, `comments.py` `95%`), plus post-`ruff format` sniff/sanitizer verification (`53 passed in 6.03s`).
  - Frontend Vitest + V8 Coverage: `8 test files / 259 passed (259)` in `70.72s` (`99.55%` Stmts, `95%` Branch, `100%` Funcs, `99.65%` Lines), plus post-rebase `viewRegistry` + CSS layout run (`3 test files / 78 passed` in `13.60s`).
  - Playwright E2E (`kanban/web/e2e/done-ticket-comment-svg.spec.ts` using mocked browser API routes): `4 passed` (`38.3s`), `2 skipped` (`01-split-pane-done-svg-light-dark` intentionally skipped on `tablet-portrait` and `mobile` via `test.skip(testInfo.project.name !== 'desktop', ...)`).
- **`docs/qa/KAN-561/build-check.txt`:**
  - `ruff format --check` (`695 files already formatted`), `ruff check` (`All checks passed!`), `mypy` (`Success: no issues found in 13 source files`), `lint-imports` (`Contracts: 2 kept, 0 broken.`), `check_no_dashes` (exit 0), `ZERO_INLINE_STYLES_IN_DIFF`, `tsc -b --noEmit`, `eslint . --max-warnings 0`, and `vite build` (`770 modules transformed`, `built in 1.48s`) all passed cleanly.

---

## 5. Final Certification

- **Grade:** A
- **Verdict:** READY
