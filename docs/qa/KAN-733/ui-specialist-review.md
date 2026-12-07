# UI Specialist Review - KAN-733 (SEC-CNTWEB-001)

- **Ticket:** `KAN-733` (`[SEC-CNTWEB-001][CRITICAL] Inbound SCM Webhook Pre-Size-Check Memory DoS, Unbounded DB Amplification, and Unsanitized Artifact URLs`)
- **Commit Reviewed:** `179f1f79` (merged on `main`)
- **Reviewer Role:** UI Designer / UI Specialist (Mandatory API + UI Dual Specialist Gate)
- **Visual Screenshots:** N/A - Non-UI Ticket (zero frontend component, layout, or stylesheet changes)
- **Verdict:** `APPROVED`

---

## 1. Scope & Non-Disruptive Verification

`KAN-733` is a pure backend webhook ingestion and sanitization hardening change scoped to:
- `kanban/api/v1/webhooks_scm.py`
- `kanban/tests/api/test_sec_cntweb_001.py`

Zero frontend components, stylesheets, routes, or REST response DTO schemas were modified. Authorized webhook deliveries return the exact same `200 OK` JSON contract (`status`, `provider`, `delivery_id`, `links_created`, `issues_linked`).

---

## 2. Frontend SCM Artifact & Git Links Consumer Compatibility Audit

### 2.1 HTTPS-Only Sanitized Artifact URLs (`kanban/api/v1/webhooks_scm.py:L85-L99`)
- `_sanitize_artifact_url` validates PR, commit, and branch URLs with `is_safe_url(...)`, rejects control/whitespace characters, and enforces `https://` with a non-empty `netloc`, storing `""` when a URL is disallowed (`javascript:`, `data:`, `http://`, `mailto:`, or malformed).
- **UI Impact:** Legitimate forge URLs (`https://github.com/...`, `https://gitlab.com/...`, Forgejo/Gitea HTTPS links) are preserved verbatim. Disallowed URIs degrade safely to empty string `""` (matching the existing non-null `scm_artifacts.url` string contract) rather than persisting dangerous `href` payloads into UI link consumers.

### 2.2 Plain-Text Normalized Artifact Titles (`kanban/api/v1/webhooks_scm.py:L102-L122`)
- `_normalize_artifact_title` normalizes PR (`<=255` chars), commit (`<=200` chars), and branch (`<=255` chars) titles through `normalize_plain_text(...)` with deterministic fallbacks (`PR #{ext_id}`, `Commit {c_id[:8]}`, `"branch"`).
- **UI Impact:** Titles surfaced in `objects.title`, `object_links.target_key_snapshot`, `LinksListResponse` (`kanban/api/v1/schemas/links.py:L58-L67`), and `LinkAuditorStudio.tsx` (`ObjectSnapshot.title`) remain clean, bounded plain text free of HTML tags, zero-width characters, and control sequences, improving visual hygiene with zero schema breakage.

### 2.3 Cross-Project Prefix Isolation & Bounded Delivery UX
- `_resolve_matching_issues` (`L430-L462`) enforces `split_part(o.canonical_key, '-', 1) = p.identifier AND o.canonical_key = ANY(:keys)`, eliminating spurious cross-project SCM links (such as `CVE-1` or `OTHER-1` falsely linking to local issue `#1`) in issue link lists.
- Requiring non-empty `external_id` prevents cross-PR overwrites in `scm_artifacts`, and bounding extraction/batch linking (`MAX_COMMITS_PER_DELIVERY=50`, `MAX_KEYS_PER_ARTIFACT=20`, `MAX_UNIQUE_KEYS_PER_DELIVERY=100`) plus streaming `413 PAYLOAD_TOO_LARGE` and `429 RATE_LIMITED` guards protects UI responsiveness against webhook-induced DB/memory saturation.

---

## 3. Final Verdict

**`APPROVED`** - Backend webhook hardening in commit `179f1f79` (`kanban/api/v1/webhooks_scm.py`) is 100% compatible with all frontend SCM Artifact and Git Links rendering consumers (`LinksListResponse`, `LinkAuditorStudio.tsx`, and issue drawer link surfaces), strengthening client-side URL/title safety with zero UI regressions.
