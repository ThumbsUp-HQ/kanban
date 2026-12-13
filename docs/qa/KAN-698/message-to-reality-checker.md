## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `Makefile` | `L50-L67` | Primary Source |
| `deploy/compose/docker-compose.yml` | `L160-L173, L179-L185, L302-L309, L319-L326` | Primary Source |
| `docker-compose.yml` | `L158-L171, L177-L183, L300-L307, L314-L321` | Primary Source |
| `kanban/security/service_auth.py` | `L101-L116` | Primary Source |
| `kanban/tests/contracts/test_storage_and_url_contracts.py` | `L407-L478, L515-L521` | Test |
| `tests/deploy/test_sec_infra_009.py` | `L1-L172` | Test |

---

# Forensic Verification Proof Packet: KAN-698 (SEC-INFRA-009)

## Summary of Remediation
Hardened `docker-compose.yml`, `deploy/compose/docker-compose.yml`, `Makefile`, `kanban/security/service_auth.py`, and `kanban/tests/contracts/test_storage_and_url_contracts.py` to close CWE-269 (`SEC-INFRA-009`) so internet-egressing `agent-runtime` never receives root `MASTER_KEK` or writable access to `git_mirrors_data` shared with `kanban-api`:

1. **Removed Root `MASTER_KEK` From `agent-runtime` (`docker-compose.yml`, `deploy/compose/docker-compose.yml`):**
   - Added dedicated scoped secret `agent_runtime_key` (`./deploy/secrets/agent_runtime_key.txt` / `../secrets/agent_runtime_key.txt`) containing only the pre-derived `HKDF-SHA256(root_kek, "internal-service-v2/agent-runtime")` subkey.
   - Removed `master_kek` from `agent-runtime.secrets` and removed `KANBAN_MASTER_KEK_FILE` from `agent-runtime.environment`, replacing it with `KANBAN_SERVICE_KEY_FILE: "/run/secrets/agent_runtime_key"`.
   - Updated `derive_internal_service_key()` in `kanban/security/service_auth.py` (lines 103-111) to honor `KANBAN_SERVICE_KEY_FILE` strictly when `principal == "agent-runtime"` and fail closed (`KeyMaterialError`) on missing or malformed key files, while preventing cross-principal key reuse (`mcp-gateway`, `kanban-api`).
2. **Read-Only `git_mirrors_data` Mount & Egress Allowlisting:**
   - Changed `agent-runtime` mirror mount to `git_mirrors_data:/var/lib/kanban/data/git-mirrors:ro` in both `docker-compose.yml` and `deploy/compose/docker-compose.yml`.
   - Added `KANBAN_EGRESS_ALLOWLIST` default (`api.openai.com,generativelanguage.googleapis.com,api.anthropic.com`) and labeled `egress_llm_net` with `com.kanban.egress_policy: "allowlisted-llm-providers-only"`.
   - Updated `Makefile` `compose-check` temp placeholder cleanup to handle `agent_runtime_key.txt` and updated `kanban/tests/contracts/test_storage_and_url_contracts.py` (`_assert_agent_runtime_parity`) to enforce `:ro` + scoped `KANBAN_SERVICE_KEY_FILE` + zero root `master_kek` on `agent-runtime` in both Compose files.

## Mapping of Ticket Requirements & Test Proof

| Requirement | Implementation Reference | Automated Proof |
| :--- | :--- | :--- |
| Remove `master_kek` / `KANBAN_MASTER_KEK_FILE`; use scoped service subkey | `docker-compose.yml`, `deploy/compose/docker-compose.yml`, `kanban/security/service_auth.py` lines 103-111 | `tests/deploy/test_sec_infra_009.py::test_sec_infra_009_scoped_service_key_signs_valid_agent_runtime_auth`, `test_sec_infra_009_blocks_master_kek_and_writable_mirrors_on_agent_runtime` |
| Mount `git_mirrors_data` read-only (`:ro`) in `agent-runtime` | `docker-compose.yml`, `deploy/compose/docker-compose.yml`, `test_storage_and_url_contracts.py` | `tests/deploy/test_sec_infra_009.py::test_sec_infra_009_blocks_master_kek_and_writable_mirrors_on_agent_runtime`, `test_storage_and_url_contracts.py` |
| Egress allowlist policy & Compose network parity | `docker-compose.yml`, `deploy/compose/docker-compose.yml`, `Makefile` | `tests/deploy/test_sec_infra_009.py::test_sec_infra_009_egress_allowlist_and_compose_network_policy_parity`, `make compose-check` |
| Fail-closed `KANBAN_SERVICE_KEY_FILE` checks | `kanban/security/service_auth.py` lines 103-111 | `tests/deploy/test_sec_infra_009.py::test_sec_infra_009_service_key_file_fails_closed_on_missing_or_invalid_key` |

## Verification Metrics (`docs/qa/KAN-698/unit-test-results.txt` & `docs/qa/KAN-698/build-check.txt`)
- Required KAN-698 + Storage Contract Suite (`-W error`): **15 passed** (`tests/deploy/test_sec_infra_009.py` + `kanban/tests/contracts/test_storage_and_url_contracts.py`, 0 warnings).
- Compose, Role & Network Regression Suite (`-W error`): **29 passed** (`test_sec_infra_009.py`, `test_sec_infra_008.py`, `test_check_compose_networks.py`, 0 warnings).
- Security, Service Auth & Worker Suite: **19 passed** under `-W error` (`test_storage_and_url_contracts.py`, `test_internal_route_isolation.py`, `test_docs_service_auth_guide.py`) + **9 passed** in `agent/tests/cli/test_run_gate_worker.py` (pre-existing third-party `google.genai.types` docstring escape warnings only).
- Combined Line+Branch Coverage: `kanban/security/service_auth.py` **99%**, `tests/deploy/test_sec_infra_009.py` **100%**, combined **99%**.
- `make compose-check`: exited 0 (`PASS: Docker Compose network isolation and hardening policies verified.`, zero leftover `deploy/secrets` files).
- Static Gates (`docs/qa/KAN-698/build-check.txt` / `docs/qa/KAN-698/build-or-typecheck.txt`): `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, `python -m scripts.check_no_dashes --all`, `python -m scripts.check_compose_networks`, and `python -m scripts.check_docs_taxonomy` all exited 0.
- `docs/qa/KAN-698/changed-files-manifest.txt`: verified via `sha256sum -c` (0 mismatches).
