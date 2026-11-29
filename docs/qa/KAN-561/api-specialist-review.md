# API Specialist Gate Review - KAN-561 ([KB-DONE-COMMENT-AND-SVG-UPLOAD])

- **Reviewer Persona:** Backend Architect (`backend-architect.md`)
- **Ticket:** `KAN-561` (`[KB-DONE-COMMENT-AND-SVG-UPLOAD]`)
- **Scope Audited (Read-Only):**
  - `kanban/api/v1/attachments.py`
  - `kanban/attachments/sniff.py`
  - `kanban/attachments/raster.py`
  - `kanban/content/svg_sanitizer.py`
  - `kanban/services/issues.py`
  - `kanban/services/comments.py`
  - `kanban/workflows/async_gate.py`
  - `kanban/security/headers.py`
  - `deploy/caddy/Caddyfile`
  - `kanban/security/granular_permissions.py`, `kanban/security/permissions.py`
  - `docs/qa/KAN-561/git-diff.patch`, `docs/qa/KAN-561/unit-test-results.txt`, `docs/qa/KAN-561/build-check.txt`

---

## 1. Security & RBAC Architecture Review

### A. Attachment Upload ACLs, Pre-Stream Defense, and Key Custody (`kanban/api/v1/attachments.py`)
- **Fail-Closed HMAC Key Custody (`get_attachment_service`, lines 76-86):** Production requests no longer fall back to an all-zero HMAC key when `key_material` is absent; zero-key fallback is strictly gated on `PYTEST_CURRENT_TEST`, otherwise raising HTTP 500 `KEY_MATERIAL_UNAVAILABLE`.
- **Pre-Stream DoS & Auth Precheck (`_verify_project_upload_precheck`, lines 204-236 & line 345):** Runs before `_read_stream_payload(request)` (`MAX_ATTACHMENT_BYTES = 26_214_400`, 25 MiB) so callers lacking project-level `Capability.COMMENT | Capability.EDIT` or `{issue:comment, field:attach_files}` fail fast with HTTP 403 before payload buffering.
- **Anti-Enumeration, Archived Guard, and Issue-Scoped ACLs (`_verify_upload_permissions`, lines 239-327):**
  - When `issue_id` is supplied, joins `Issue` with `ObjectRecord` (`deleted_at IS NULL`), verifies `Capability.VIEW in issue_caps` -> `404` anti-enumeration BEFORE checking `obj.archived_at is not None` -> `409 ISSUE_ARCHIVED`.
  - Authorizes issue-scoped uploads for callers holding either `(Capability.COMMENT and issue:comment)` or `(Capability.EDIT and field:attach_files)` via `object_id=target_issue_id`, enabling `VIEWER` / issue-commenters (including on `Done` issues) to attach images/SVGs in comments while preserving `403 INSUFFICIENT_PERMISSION` (`field:attach_files`) on project-level uploads without `issue_id`.

### B. SVG Sniffing, Sanitization, and Serving Shield (`sniff.py`, `raster.py`, `svg_sanitizer.py`, `headers.py`, `Caddyfile`)
- **SVG Preamble & MIME Sniffing (`kanban/attachments/sniff.py`):**
  - `_strip_svg_preamble` (lines 93-120) strips UTF-8 BOM, whitespace, `<?xml ... ?>`, `<!-- ... -->`, and benign `<!DOCTYPE svg ...>` (explicitly excluding `[` internal DTD subsets) within `_SVG_PREAMBLE_LIMIT = 4096`, immediately rejecting `<!doctype html` / `<html` vectors.
  - `_SVG_RELAXED_DECLARED_TYPES` (`""`, `text/plain`, `application/octet-stream`, `text/xml`, `application/xml`, `image/svg+xml`) is strictly scoped to files detected as `image/svg+xml` with a `.svg` extension (`lines 192-203`), preserving strict extension and magic-byte consistency checks (`_check_special_type_hints` and `EXTENSION_TO_MEDIA_TYPE`).
- **Hardened SVG XML/CSS Sanitization (`kanban/content/svg_sanitizer.py` & `kanban/attachments/raster.py`):**
  - `_decode_and_guard_input` rejects UTF-16 lone surrogates (`SURROGATE_MIN..SURROGATE_MAX`), non-UTF-8 BOMs, and invisible/control chars, capped at `DEFAULT_MAX_SVG_BYTES = 2_097_152` (2 MiB, enforced both pre- and post-sanitization in `_process_svg`).
  - `_parse_and_validate_xml_root` rejects `<!ENTITY`, internal DTD subsets (`<!DOCTYPE ... [...`), and non-`<?xml` PIs before stripping benign `<!DOCTYPE svg ...>` and parsing with `defusedxml.ElementTree.fromstring(..., forbid_dtd=True, forbid_entities=True, forbid_external=True)`.
  - `_prune_disallowed_subtrees` removes both non-allowlisted tags and any foreign XML namespaces (`ns and ns != "http://www.w3.org/2000/svg"`).
  - `_sanitize_paint_attrs` + `_decode_css_escapes` decode CSS hex/character escapes across `_PRESENTATION_CSS_ATTRS` before blocking forbidden CSS tokens and non-local `url(...)` references.
  - `_process_svg` extracts positive integer pixel dimensions from `width`/`height` or falls back to `viewBox` (`_parse_svg_px_dimension`).
- **SVG Serving & CSP Narrowing (`attachments.py`, `headers.py`, `deploy/caddy/Caddyfile`):**
  - Both `/attachments/{id}` and `/attachments/{id}/content` return `Content-Security-Policy: default-src 'none'; sandbox`, `Vary: Sec-Fetch-Dest`, `X-Content-Type-Options: nosniff`, `Cross-Origin-Resource-Policy: same-origin`, `Cache-Control: private, max-age=300`, and serve `Content-Disposition: inline` ONLY when `Sec-Fetch-Dest: image` and `download != "1"` (defaulting to `attachment` otherwise).
  - Global CSP in `kanban/security/headers.py` (line 35) and `deploy/caddy/Caddyfile` (line 13) preserves valid W3C CSP3 `img-src 'self' blob: data:;` (preventing Chrome QR/data-URI rejection per `KANBA-164..170`) while switching Caddy to `?Content-Security-Policy` and `SecurityHeadersMiddleware` route-CSP passthrough so served SVGs carry `Content-Security-Policy: default-src 'none'; sandbox` and `SafeMarkdownPreview`/`mediaUrlResolver` block `data:image/svg+xml` in user Markdown.

### C. Done-State Comments, Archived Read-Only Guard, and Gate Lease Release (`comments.py`, `issues.py`, `async_gate.py`)
- **Issue-Scoped ACLs & Archived Issue Protection (`kanban/services/comments.py` & `kanban/services/issues.py`):**
  - `serialize_issue` (`issues.py` line 720) and `create_comment`, `list_comments`, `add_reaction`, `delete_reaction` (`comments.py` lines 274, 439, 767, 837) pass `object_id=issue.id` when evaluating granular permissions.
  - `_ensure_issue_not_archived` (`comments.py` lines 246-255) is enforced on `create_comment`, `update_comment`, `delete_comment`, `add_reaction`, and `delete_reaction`, returning `409 ISSUE_ARCHIVED` on archived issues while allowing comments and reactions on `Done` (`completed`) issues.
- **Done Gate Lease Release (`kanban/workflows/async_gate.py`, lines 830-846):**
  - `GateCoordinator.record_decision` releases any active `IssueLease` via `release_issue_lease` prior to updating `issue.state_id` when entering a `completed` state group, preventing DB `LEASE_HELD` failures on `UPDATE issues`.

---

## 2. Observed Test & Build Verification (`docs/qa/KAN-561/`)

- **Backend Pytest + Coverage (`unit-test-results.txt`):** `145 passed in 99.36s` across attachment, sniffer/raster, SVG sanitizer, comments, security headers, Caddy/trusted proxy, client IP, granular RBAC, and async gate suites.
  - Line/statement coverage on modified backend files: `attachments.py` 95%, `raster.py` 95%, `sniff.py` 97%, `svg_sanitizer.py` 96%, `headers.py` 98%, `comments.py` 95%, `issues.py` 34% (targeted run), `async_gate.py` 83% (targeted run covering lease release in `test_kan561_done_gate_releases_issue_lease`).
- **Frontend Vitest + V8 Coverage (`unit-test-results.txt`):** `8 passed (8)` test files, `259 passed (259)` tests in `70.72s` (`99.55% stmts`, `95% branch`, `100% funcs`, `99.65% lines`).
- **Playwright E2E (`unit-test-results.txt`):** `4 passed`, `2 skipped` (`39.9s`) on `e2e/done-ticket-comment-svg.spec.ts` (`01-split-pane-done-svg-light-dark` passed on `desktop` and skipped on `tablet-portrait`/`mobile`; `02-drawer-and-responsive-done-svg` passed across `desktop`, `tablet-portrait`, and `mobile`).
- **Static Checks & Web Build (`build-check.txt`):** `ruff check kanban/`, `mypy` (13 source files), `lint-imports` (2 contracts kept, 0 broken), `check_no_dashes` (skipping pre-existing >5 MiB `docs/qa/KANBA-205/mcp-transcript.txt`), `ZERO_INLINE_STYLES_IN_DIFF`, `tsc -b --noEmit`, `eslint . --max-warnings 0`, and `vite build` (`1.41s`) all passed.

---

Verdict: APPROVED
