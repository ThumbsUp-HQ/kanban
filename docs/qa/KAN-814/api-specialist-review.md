# API Specialist Gate Review - KAN-814 (`SEC-PUBSHR-006`)

- **Ticket:** `KAN-814` (`[SEC-PUBSHR-006] Unscrubbed Editable Custom Field Values Bypass show_attachments and Metadata Scrubbing`, `CWE-200`)
- **Specialist Reviewer:** `backend-architect` (API & Public Share Data Boundary Gate)
- **Merged Commit Audited:** `c6375923180d819de12d17f269810482e164ffa2` (`main` HEAD `f280adbb354d1d4dfed5d53b3c654ada484482c9`)
- **Verdict:** **APPROVED**

---

## 1. Executive Summary

Forensic audit of commit `c6375923180d819de12d17f269810482e164ffa2` (`main` HEAD `f280adbb354d1d4dfed5d53b3c654ada484482c9`) confirms that `SEC-PUBSHR-006` (`CWE-200`) is closed fail-closed across both the unauthenticated public-share service layer and the Pydantic v2 wire schema boundary:

1. **Strict Allowlisted `PublicCustomFieldValueType` DTO Boundary:** `PublicShareCustomFieldValue.value` in `kanban/api/v1/schemas/public_share.py` replaces unconstrained `Any` with bounded `PublicCustomFieldValueType` (`str | int | float | bool | None`, flat `dict[str, PublicCustomFieldPrimitive]` capped at `32` keys / `128`-char keys, or `list[PublicCustomFieldPrimitive | PublicCustomFieldSafeDict]` capped at `64` items, with `16384`-char string ceiling and finite-float enforcement) backed by a `mode="before"` `@field_validator`.
2. **Recursive Attachment & Secret Scrubbing (`show_attachments=False`):** `_sanitize_public_custom_field_value` in `kanban/services/public_share_service.py` applies `scrub_text`, redacts raw email addresses (`[REDACTED:EMAIL]`), and when `not policy.show_attachments` recursively invokes both `strip_inline_attachments` (Markdown links/images, HTML media/anchor tags, percent-encoded paths, and bare `attachment://` or `/api/v1/attachments/` URIs) and `_strip_http_attachment_urls` (absolute `http(s)://.../api/v1/attachments/...` URLs including percent-encoded and query-bearing URLs) across scalar, list, and dict custom field values on both `GET /api/v1/public/shares/{token}/issues` and `GET /api/v1/public/shares/{token}/issues/{issue_key}`.
3. **Policy-Aware Principal Omission & Private Key Redaction:** User/member/person/principal/assignee custom fields and principal-shaped dicts are omitted (`_OMIT_CUSTOM_FIELD`) when `not policy.show_assignees`. When `policy.show_assignees` is `True`, principal dicts are restricted to the positive display allowlist `_PUBLIC_USER_DICT_KEYS` (`display_name`, `name`, `kind`, `avatar_url`, `initials`, `color_token`), unconditionally stripping `email`, `principal_id`, `user_id`, `password_hash`, `oauth_subject`, `sub`, `ldap_dn`, `totp_secret`, and `recovery_codes`.
4. **Fail-Safe Normalization Without HTTP `500`s & Full Coverage:** Malformed, deeply nested, non-finite, or oversized PostgreSQL `value_json` payloads normalize deterministically into valid `PublicCustomFieldValueType` values without raising `ValidationError` (`500`). Automated verification passes **107/107** tests (`94` public-share security/API tests + `13` parity/custom-field API tests) with **96%** branch+statement coverage on `public_share.py` and **97%** on `public_share_service.py` (**97%** combined), and `0` static analysis warnings across the repository.

---

## 2. Artifacts Audited Directly from Disk

- `kanban/api/v1/schemas/public_share.py` (lines 1-808)
- `kanban/services/public_share_service.py` (lines 1-3187)
- `kanban/tests/api/test_sec_pubshr_006.py` (lines 1-1353)
- `docs/qa/KAN-814/git-diff.patch` (lines 1-1756)
- `docs/qa/KAN-814/unit-test-results.txt` (lines 1-44)
- `docs/qa/KAN-814/build-check.txt` (lines 1-34)
- `docs/qa/KAN-814/contract-sample.json` (lines 1-122)

---

## 3. Forensic Security & Architecture Verification

### 3.1 Strict Allowlisted `PublicCustomFieldValueType` & OpenAPI Schema Stability (`kanban/api/v1/schemas/public_share.py`)

- **Bounded Type Aliases (`lines 386-403`):**
  - `MAX_PUBLIC_CUSTOM_FIELD_LIST_ITEMS = 64` (`line 386`)
  - `MAX_PUBLIC_CUSTOM_FIELD_DICT_KEYS = 32` (`line 387`)
  - `MAX_PUBLIC_CUSTOM_FIELD_STRING_LEN = 16384` (`line 388`)
  - `MAX_PUBLIC_CUSTOM_FIELD_DICT_KEY_LEN = 128` (`line 389`)
  - `PublicCustomFieldPrimitive = str | int | float | bool | None` (`line 391`)
  - `PublicCustomFieldSafeDict = Annotated[dict[str, PublicCustomFieldPrimitive], Field(max_length=MAX_PUBLIC_CUSTOM_FIELD_DICT_KEYS)]` (`lines 392-395`)
  - `PublicCustomFieldValueType` (`lines 396-403`) permits only primitives, a bounded flat `PublicCustomFieldSafeDict`, or a bounded `list[PublicCustomFieldPrimitive | PublicCustomFieldSafeDict]`.
- **Runtime Validator Enforcement (`lines 406-478`):**
  - `_validate_public_cf_primitive` (`lines 406-425`) rejects non-finite floats (`not math.isfinite(val)` -> `ValueError`, `lines 412-415`), strings exceeding `16384` chars (`lines 417-423`), and any non-primitive Python type (`object()`, `bytes`, `UUID`, `datetime`, `set`, `tuple`, `lines 424-425`).
  - `_validate_public_cf_dict` (`lines 428-444`) enforces `len(val) <= 32`, non-empty `str` keys of length `1..128`, and scalar primitive values (blocking nested dicts and nested lists inside dicts).
  - `PublicShareCustomFieldValue._validate_allowlisted_value` (`lines 457-478`) enforces `len(val) <= 64` on lists and restricts list elements to validated flat dicts or validated primitives (blocking nested lists `[[...]]`).
- **OpenAPI 3.1 Contract Stability:** Using `Annotated[..., Field(max_length=...)]` over JSON primitives, flat object maps, and 1-level arrays replaces unconstrained `Any` with a deterministic JSON Schema union while preserving 100% compatibility with all editable custom field formats (`text`, `url`, `number`, `select`, `multi_select`, `date`, `boolean`, option objects, and scrubbed user display dicts), verified by `test_feature_comparison_parity.py` (`10 passed`).

### 3.2 Recursive Attachment & Secret Scrubbing (`kanban/services/public_share_service.py`)

- **String Scrubber (`_scrub_public_cf_string`, `lines 698-709`):**
  - Invokes `scrub_text(text)` (`line 700`) to redact embedded credentials/API keys and `_RE_EMAIL_ADDR.sub("[REDACTED:EMAIL]", cleaned)` (`lines 701-702`) to redact raw email addresses in free-form strings regardless of policy toggles.
  - When `not policy.show_attachments and cleaned` (`lines 703-705`), runs:
    1. `strip_inline_attachments(cleaned)` (`line 704`, defined at `lines 583-590`), removing Markdown links/images, HTML media/anchor tags (`<img>`, `<a>`, `<source>`, `<video>`, `<object>`, etc., including `srcset`), percent-encoded paths (`%61ttachments` up to 3 decode passes in `_is_attachment_uri` at `lines 366-392`), and bare `attachment://att_<uuid>`, `attachment://<uuid>`, and `/api/v1/attachments/<uuid>[/content]` URIs.
    2. `_strip_http_attachment_urls(cleaned)` (`lines 678-695`, `line 705`), parsing `http(s)://` URLs via `urlsplit`, preserving trailing punctuation (`.,;:!?`), reconstructing `path` + `?query`, and stripping any full origin URL whose path resolves to `/api/v1/attachments/...` under `_is_attachment_uri`.
- **Recursive Container Coverage & Hydration Integration (`lines 724-808, 1846-1885`):**
  - `_sanitize_public_custom_field_value` (`lines 774-808`) scrubs scalar primitives (`line 808`), dict values (`_sanitize_cf_dict` at `lines 741-771`), and list elements (both dict items and scalar items at `lines 788-806`).
  - `_hydrate_public_issues` (`lines 1846-1885`) continues to restrict queries strictly to `CustomFieldDefinition.field_kind == "editable"` and `CustomFieldDefinition.is_enabled.is_(True)` when `policy.show_fields` is `True` (never querying scripted `CustomFieldValue`), sanitizes every `val_json`, skips `_OMIT_CUSTOM_FIELD` rows (`lines 1870-1876`), and feeds both `list_public_issues` (`line 1970`) and `get_public_issue` (`line 2007`). Issue history (`_sanitize_history_record`, `lines 2135-2145`) remains restricted to `_ALLOWED_FIELD_CHANGE_KEYS = {"priority_id", "priority", "state_id", "state"}` (`lines 197-199`), preventing custom-field leak side channels via `/history`.

### 3.3 User/Principal Redaction & Malformed JSONB Resilience (`kanban/services/public_share_service.py`)

- **Principal Detection & `show_assignees` Policy Enforcement (`lines 599-668, 711-771, 781-806`):**
  - Field formats in `_USER_CUSTOM_FIELD_FORMATS` (`user`, `users`, `member`, `members`, `person`, `persons`, `principal`, `principals`, `assignee`, `assignees`, `lines 599-612`) return `_OMIT_CUSTOM_FIELD` immediately when `not policy.show_assignees` (`lines 781-783`).
  - `_is_principal_dict` (`lines 711-721`) identifies principal/user dicts embedded in any field format via `_PRINCIPAL_DICT_MARKERS` (`lines 613-638`) or `kind` in `_PRINCIPAL_KIND_VALUES` + `name`/`id` (`lines 639-641, 717-721`), returning `_OMIT_CUSTOM_FIELD` when `not policy.show_assignees` (`lines 748-750`, plus list-wide omission when all principal items in a list are omitted at `lines 796-798, 804-805`).
  - When `policy.show_assignees` is `True`, principal dicts keep only `_PUBLIC_USER_DICT_KEYS` (`display_name`, `name`, `kind`, `avatar_url`, `initials`, `color_token`, `lines 666-668, 760-762`), and non-principal dicts drop all `_SENSITIVE_DICT_KEYS` (`email`, `user_email`, `mail`, `principal_id`, `user_id`, `assignee_id`, `member_id`, `oauth_subject`, `sub`, `password_hash`, `hashed_password`, `ldap_dn`, `totp_secret`, `recovery_codes`, `salt`, `token`, `secret`, `api_key`, `private_key`, `session_id`, `lines 642-665, 763-764`). Principal dicts containing only sensitive keys collapse to empty and return `_OMIT_CUSTOM_FIELD` (`lines 769-770`).
- **Zero-`500` Normalization of Malformed DB `value_json` (`lines 724-808`):**
  - Non-finite floats and unexpected types coerce to `None` (`lines 734-738`); nested dicts/lists beyond depth 1 are skipped (`lines 765-766, 800-801`); oversized strings, keys, dicts, and lists are truncated to the schema's exact ceilings (`lines 706-707, 753-755, 792-793`), guaranteeing `PublicShareCustomFieldValue` instantiation in `_hydrate_public_issues` never raises `ValidationError` on legacy or corrupted JSONB rows.

---

## 4. Wire Contract Stability & Prior Hardening Non-Regression

Inspection of `docs/qa/KAN-814/contract-sample.json` (`lines 1-122`) and execution of the full public-share regression suite confirm:

- Legitimate editable custom fields (`text`, `url`, `number`, `select`, `multi_select`, `date`, `boolean`, option dicts, and allowlisted user display objects) serialize identically when policy flags permit disclosure (`test_sec_pubshr_006_happy_path_all_editable_types`, `test_sec_pubshr_006.py:174-366`).
- `KAN-634` (`SEC-PUBSHR-008` `Cache-Control: no-store, max-age=0`, `X-Robots-Tag: noindex, nofollow, noarchive`, `Referrer-Policy: no-referrer`, and `25ms` timing floor), `KAN-635` (`SEC-PUBSHR-009` linear-time inline attachment stripping), and `KAN-813` (`SEC-PUBSHR-005` fresh-AAL2 admin token unsealing and `no-store` admin headers) remain 100% intact and passing.

---

## 5. Automated Test, Coverage & Static Gate Evidence

- **Test Execution (`docs/qa/KAN-814/unit-test-results.txt:1-44`):**
  - **94 passed in 35.70s** across `test_sec_pubshr_006.py` (8 tests covering happy path, attachment/HTTP-URL/email/principal scrubbing, `PATCH` policy toggle parity, disabled/scripted field exclusion, schema rejection of 22 hostile shapes, service sanitizer resilience, 8-way concurrent mixed-policy bursts, and non-superuser `kanban_app` `FORCE RLS` cross-tenant isolation), `test_sec_pubshr_005.py`, `test_sec_pubshr_001.py`, `test_sec_pubshr_002.py`, `test_sec_pubshr_003.py`, `test_sec_pubshr_004.py`, `test_sec_pubshr_008.py`, `test_sec_pubshr_009.py`, `test_public_shares_api.py`, and `test_public_shares_rls_and_scrubbing.py`.
  - **13 passed in 5.64s** across `test_feature_comparison_parity.py` and `test_editable_custom_fields_api.py` (**107 passed total, `0` failures**).
- **Branch + Statement Coverage (`docs/qa/KAN-814/unit-test-results.txt:24-30`, `>=95%` mandate):**
  - `kanban/api/v1/schemas/public_share.py`: **96%** (`447` stmts, `12` miss, `64` branches, `8` partial)
  - `kanban/services/public_share_service.py`: **97%** (`1090` stmts, `20` miss, `464` branches, `27` partial)
  - **Combined Total:** **97%** (`1537` stmts, `32` miss, `528` branches, `35` partial)
- **Repository-Wide Static & Architecture Checks (`docs/qa/KAN-814/build-check.txt:1-34`):**
  - `uv run ruff check .` -> `All checks passed!`
  - `uv run ruff format --check .` -> `4338 files already formatted`
  - `uv run mypy` -> `Success: no issues found in 1747 source files`
  - `uv run lint-imports` -> `Analyzed 1556 files, 6798 dependencies. Contracts: 2 kept, 0 broken.`
  - `uv run python -m scripts.check_no_dashes --all` -> clean (`0` errors)

---

## 6. Gate Decision

**APPROVED** - Commit `c6375923180d819de12d17f269810482e164ffa2` (`main` HEAD `f280adbb354d1d4dfed5d53b3c654ada484482c9`) closes `SEC-PUBSHR-006` fail-closed with bounded schema allowlisting, recursive policy-aware scrubbing, zero-`500` JSONB normalization, `FORCE RLS` tenant isolation, and `>=95%` branch+statement coverage across both modules.
