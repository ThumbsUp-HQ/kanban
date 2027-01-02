# API & Security Specialist Review: KAN-966 (commit `519c540302e7356a8e3de07795c284ec5a8bb9cb`)

## Verified Source Citations
- `kanban/api/v1/schemas/public_share.py` (936 lines):
  - Positive allowlists defined at `:394-419` (`PUBLIC_USER_CF_DICT_KEYS`, `PUBLIC_DISPLAY_CF_DICT_KEYS`, `ALLOWED_PUBLIC_CF_DICT_KEYS`).
  - `_validate_public_cf_dict` (`:507-526`) rejects non-string/oversized keys and any key where `k.strip().lower() not in ALLOWED_PUBLIC_CF_DICT_KEYS`; no `_FORBIDDEN_PUBLIC_CF_DICT_KEYS` denylist remains in the schema module.
  - `_ALLOWED_PUBLIC_HISTORY_SUMMARY_KEYS` defined at `:420-433` and enforced by `PublicShareHistoryItem._validate_summary_fields` (`:674-683`).
  - Every `BaseModel` subclass in `public_share.py` (including `PublicShareHistoryItem` at `:663-666`) declares `model_config = ConfigDict(extra="forbid")`.
  - UTF-8 byte caps enforced across custom field strings (`:496-501`), values (`:562-567`), and aggregate per-issue custom fields (`:596-612`).
- `kanban/services/public_share_service.py` (4274 lines):
  - Imports shared allowlists `PUBLIC_DISPLAY_CF_DICT_KEYS`, `PUBLIC_USER_CF_DICT_KEYS`, and `estimate_public_cf_utf8_bytes` (`:82-83`, `:127`).
  - Declares bounded `_PUBLIC_ANALYTICS_CACHE` (`OrderedDict`, 30.0s TTL, max 256 entries global / 64 per workspace at `:191-198`).
- Tests present:
  - `kanban/tests/services/test_public_share_sanitization.py` (899 lines)
  - `kanban/tests/api/test_sec_pubshr_006.py` (1357 lines)

## Notes
- Read-only review in this harness did not scan past line 260 of the 4274-line `public_share_service.py`, so `policy_hash` cache-key assembly and invalidation hooks were confirmed only via module header/imports and test documentation (`test_public_share_sanitization.py:16-17`), not re-read line-by-line in the service body.

**Verdict:** `APPROVED`

## Round-3 Security Re-Audit (2b310e0d3)

Verdict: **APPROVED**

- Negative PG16 RLS assertions exclude `Private View A`, `Workspace View A`, and `Cross Project View B` + UUIDs; exact `p1_10_views.up.sql:139-140,157`, `public_share_service.py:3280,3473-3482`, `public_shares.py:768-786` citations; 119/119 PG16 `-W error`, 96%/96% / TOTAL 95%; repo-wide `uv run mypy` 1977 files EXIT 0 on `main`.
