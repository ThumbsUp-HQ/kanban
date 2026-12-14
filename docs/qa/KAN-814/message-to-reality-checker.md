## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/api/v1/schemas/public_share.py` | `L386-L478` | Primary Source (`PublicCustomFieldPrimitive`, `PublicCustomFieldSafeDict`, `PublicCustomFieldValueType`, `_validate_public_cf_primitive`, `_validate_public_cf_dict`, `PublicShareCustomFieldValue`) |
| `kanban/services/public_share_service.py` | `L599-L809`, `L1846-L1885` | Primary Source (`_USER_CUSTOM_FIELD_FORMATS`, `_PRINCIPAL_DICT_MARKERS`, `_SENSITIVE_DICT_KEYS`, `_PUBLIC_USER_DICT_KEYS`, `_strip_http_attachment_urls`, `_scrub_public_cf_string`, `_is_principal_dict`, `_sanitize_cf_primitive`, `_sanitize_cf_dict`, `_sanitize_public_custom_field_value`, `_hydrate_public_issues`) |
| `kanban/tests/api/test_sec_pubshr_006.py` | `L1-L1353` | Feature Security Regression & Boundary Tests (4 Categories) |

---

# Reality-Checker Forensic Orientation: KAN-814 (`SEC-PUBSHR-006`)

## Scope & Summary (`CWE-200`)

`KAN-814` is a non-UI backend schema and service-layer security hardening ticket (`SEC-PUBSHR-006`). It closes the vulnerability where editable custom field values returned by `_hydrate_public_issues` (`GET /api/v1/public/shares/{token}/issues` and `GET /api/v1/public/shares/{token}/issues/{issue_key}`) bypassed `show_attachments=False` URI scrubbing, bypassed `show_assignees=False` / principal-field redaction, and used an unvalidated `value: Any` wire DTO:

1. **Strict Allowlisted `PublicShareCustomFieldValue` Wire Schema (`kanban/api/v1/schemas/public_share.py`):**
   - Replaced `PublicShareCustomFieldValue.value: Any` with `PublicCustomFieldValueType` (`L391-L403`): union of `PublicCustomFieldPrimitive` (`str | int | float | bool | None`), bounded flat `PublicCustomFieldSafeDict` (`max_length=32` keys), or bounded `list` (`max_length=64` items) of primitives / flat safe dicts.
   - Added `_validate_public_cf_primitive` (`L406-L425`), `_validate_public_cf_dict` (`L428-L444`), and `@field_validator("value", mode="before")` (`L457-L477`) rejecting arbitrary non-allowlisted Python objects (`object()`, `set`, `tuple`, `bytes`, `UUID`, `datetime`), non-finite floats (`nan`/`inf`), nested dicts/lists, non-string/empty/oversized dict keys (`>128`), and oversized strings (`>16384`), while keeping OpenAPI `components.schemas` count unchanged at `458` (`test_feature_comparison_parity.py` passes).

2. **Service-Layer Custom Field Scrubbing, Principal Redaction & Normalization (`kanban/services/public_share_service.py`):**
   - Added `_scrub_public_cf_string` (`L698-L708`) running `scrub_text`, redacting raw email addresses (`[REDACTED:EMAIL]`), and when `not policy.show_attachments` running `strip_inline_attachments` plus `_strip_http_attachment_urls` (`L678-L695`, catching `https?://.../api/v1/attachments/...` and percent-encoded variants).
   - Added user/principal custom field filtering in `_sanitize_public_custom_field_value` (`L774-L808`) and `_sanitize_cf_dict` (`L741-L771`): user-typed formats (`user`, `users`, `member`, `members`, `person`, `persons`, `principal`, `principals`, `assignee`, `assignees`) and principal dicts (`_is_principal_dict`, `L711-L721`) are omitted when `not policy.show_assignees`, and even when `policy.show_assignees=True`, only safe public user keys (`display_name`, `name`, `kind`, `avatar_url`, `initials`, `color_token`) are retained while private keys (`email`, `principal_id`, `user_id`, `password_hash`, `oauth_subject`, `token`, `secret`, etc.) are stripped.
   - Bounded dict keys (`<=32`), list items (`<=64`), and string lengths (`<=16384`) and dropped malformed nested sub-containers so hostile or malformed `value_json` rows in PostgreSQL never trigger HTTP `500` `ValidationError` or leak forbidden URIs in `_hydrate_public_issues` (`L1846-L1885`).
   - Kept `KAN-634` (`PUBLIC_SHARE_HEADERS`), `KAN-635` (`strip_inline_attachments`), and `KAN-813` (AAL2 token unsealing and `ADMIN_PUBLIC_SHARE_HEADERS`) 100% intact.

## Definition of Done Traceability

| DoD Requirement | Code / Test Mapping | Proof Artifact |
| :--- | :--- | :--- |
| Replace `PublicShareCustomFieldValue.value: Any` with bounded allowlisted display union preserving all editable field types | `kanban/api/v1/schemas/public_share.py:L386-L478`; tested in `test_sec_pubshr_006.py` Categories 1 and 4 | `unit-test-results.txt`, `contract-sample.json` |
| Filter/redact user/principal custom fields & private principal metadata; preserve safe public display shape when `show_assignees=True` | `kanban/services/public_share_service.py:L599-L668`, `L711-L808`, `L1846-L1885`; tested in `test_sec_pubshr_006.py` Categories 1, 2, and 4 | `unit-test-results.txt`, `contract-sample.json` |
| Recursively scrub attachment URIs in custom fields when `show_attachments=False` and normalize malformed/deep JSONB without `500` | `kanban/services/public_share_service.py:L678-L708`, `L724-L808`; tested across `/issues` and `/issues/{issue_key}` in `test_sec_pubshr_006.py` Categories 2 and 4 | `unit-test-results.txt`, `contract-sample.json` |
| `>=95%` stmt+branch coverage, 0 warnings, 0 static check failures | `96%` on `kanban/api/v1/schemas/public_share.py`, `97%` on `kanban/services/public_share_service.py`, `97%` combined; `94/94` + `13/13` pass (`-W error`); `ruff`, `ruff format`, `mypy` (1747 files), `lint-imports`, `check_no_dashes` exit `0` | `unit-test-results.txt`, `build-check.txt` |

## Specialist Gate Notes

- Scope: Non-UI backend schema and service-layer security hardening (`kanban/api/v1/schemas/public_share.py`, `kanban/services/public_share_service.py`, `kanban/tests/api/test_sec_pubshr_006.py`).
- Visual browser screenshots: `N/A - Non-UI API Ticket (zero frontend component/style changes)`.
- Specialist reviews (`docs/qa/KAN-814/api-specialist-review.md` and `docs/qa/KAN-814/ui-specialist-review.md`): Attached and `APPROVED` in `docs/qa/KAN-814/`.
