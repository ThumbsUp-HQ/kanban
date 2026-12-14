## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/ops/llms_txt.py` | `L505-L511, L608-L614` | Primary Source |
| `kanban/tests/ops/test_sec_opsio_014.py` | `L1-L466` | Test |

---
# Verification Proof Packet - KAN-676 (SEC-OPSIO-014)

## Summary of Changes
- **Target Module:** `kanban/ops/llms_txt.py`
  - Replaced maintainer-specific pre-production hostname and private LAN IPv4 address in `_SKILL_KANBAN_TICKET_MD` (line 508) and `_LLMS_TXT_TEMPLATE` (line 611) with generic operator guidance: `"the operator's protected pre-production or production instance (e.g., kanban.example.com)"`.
  - Preserved `_SKILL_REALITY_CHECKER_MD` (`CANONICAL_REALITY_CHECKER_SUBAGENT_MD`) 100% verbatim untouched.
- **New Security Regression Suite:** `kanban/tests/ops/test_sec_opsio_014.py`
  - Category 1 (`test_category1_happy_path_public_llms_routes_and_rc_parity`): Verifies GET/HEAD/304 across `/llms.txt`, `/llms-full.txt`, `/llms-skills`, `/llms-skills/{slug}.md`, and `/api/v1/system/skills`, Ed25519 signature verification, generic operator guidance presence, and byte-for-byte verbatim parity of `/llms-skills/reality-checker.md` with `CANONICAL_REALITY_CHECKER_SUBAGENT_MD`.
  - Category 2 (`test_category2_zero_internal_ip_or_preprod_hostname_disclosure`, `test_category2_fail_closed_without_master_kek_in_production`): Verifies zero occurrences of internal hostnames or RFC-1918 / link-local IPv4 ranges across all rendered `/llms.txt`, `/llms-full.txt`, `/llms-skills`, `/llms-skills/{slug}.md`, and `/api/v1/system/skills` payloads and helper functions, plus Host CRLF rejection (400), 404 slug guards, signature tamper rejection, and fail-closed 503 when `MASTER_KEK` is missing in production/standalone modes.
  - Category 3 (`test_category3_mode_and_key_source_parity`): Verifies key-source resolution across `Settings(keyring_path=...)`, `KANBAN_KEYRING_FILE`, raw key env vars, unsafe permission/symlink rejection, `OSError` path guard, and generic `kanban.example.com` default origin normalization.
  - Category 4 (`test_category4_byte_ceilings_unicode_hygiene_and_size_guards`, `test_category4_lru_cache_eviction_and_concurrency`): Verifies byte ceilings (`MAX_LLMS_TXT_BYTES`, `MAX_SKILL_BYTES`, `MAX_LLMS_FULL_BYTES`), zero Unicode em/en-dashes or UTF-16 surrogates, `RuntimeError` size guards, bounded LRU cache eviction, and concurrent HTTP route reads.

## Verification Evidence
- `docs/qa/KAN-676/unit-test-results.txt`:
  - Command 1 (`test_sec_opsio_014.py` + `test_storage_and_url_contracts.py` with `-W error`): 17 passed in 17.66s; `kanban/ops/llms_txt.py` coverage = 99% (333 statements, 0 missed, 80 branches, 5-6 partial).
  - Command 2 (`test_sec_opsio_014.py` + `test_llms_txt.py` + `test_sec_opsio_002.py` + `test_reality_checker_anti_rubber_stamp.py` + `test_security_model_contract.py` with `-W error`): 37 passed in 38.87s; `kanban/ops/llms_txt.py` coverage = 99% (333 statements, 0 missed, 80 branches, 5 partial).
- `docs/qa/KAN-676/build-check.txt`:
  - `uv run ruff check .`: All checks passed!
  - `uv run ruff format --check .`: 4195 files already formatted.
  - `uv run mypy`: Success: no issues found in 1708 source files.
  - `uv run lint-imports`: Contracts: 2 kept, 0 broken.
  - `uv run python -m scripts.check_no_dashes --all`: Exited 0 (zero forbidden em/en-dashes).
- `docs/qa/KAN-676/ui-specialist-review.md`: N/A - Non-UI / Non-API Internal Ticket.
- `docs/qa/KAN-676/api-specialist-review.md`: N/A - Non-UI / Non-API Internal Ticket.
- `docs/qa/KAN-676/git-diff.patch`: Unified diff of code and test changes.
- `docs/qa/KAN-676/changed-files-manifest.txt`: SHA-256 manifest of all modified/created files.
