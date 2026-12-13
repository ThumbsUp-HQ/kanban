## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `Makefile` | `L50-L69` | Primary Source |
| `deploy/compose/docker-compose.yml` | `L3-L328` | Primary Source |
| `docker-compose.yml` | `L3-L323` | Primary Source |
| `kanban/tests/contracts/test_storage_and_url_contracts.py` | `L421-L429, L513-L521, L529-L538` | Test |
| `tests/deploy/test_sec_infra_008.py` | `L76-L82` | Test |
| `tests/deploy/test_sec_infra_010.py` | `L1-L148` | Test |

---

# Forensic Verification Proof Packet: KAN-734 (SEC-INFRA-010)

## Summary of Remediation
Hardened `docker-compose.yml`, `deploy/compose/docker-compose.yml`, `Makefile`, `kanban/tests/contracts/test_storage_and_url_contracts.py`, and `tests/deploy/test_sec_infra_008.py` to close CWE-250 (`SEC-INFRA-010`) across tmpfs execution bounds, Valkey authentication, and non-root container service execution:

1. **Bounded `noexec,nosuid,nodev` `tmpfs` Mounts Across All 9 Services:**
   - Hardened every `tmpfs` entry in both `docker-compose.yml` and `deploy/compose/docker-compose.yml` (`/tmp`, `/run/kanban`, `/run/kanban/sandbox`, `/var/run`, `/var/run/postgresql`) with explicit `noexec,nosuid,nodev` and bounded `size=16m`/`32m`/`64m` caps.
   - Preserved `uid=10001,gid=10001,mode=0700` on `script-sandbox`'s `/run/kanban/sandbox` and added `uid=999,gid=999` on `postgres`'s `/var/run/postgresql`.
2. **Authenticated Valkey via `valkey_acl` Docker Secret:**
   - Added top-level `valkey_acl` secret (`./deploy/secrets/valkey_acl.txt` / `../secrets/valkey_acl.txt`), configured `valkey` to launch with `command: ["valkey-server", "--aclfile", "/run/secrets/valkey_acl", "--save", "60", "1"]` + authenticated `valkey-cli` healthcheck, and mounted `valkey_acl` alongside `KANBAN_VALKEY_ACL_FILE: "/run/secrets/valkey_acl"` into `kanban-api` only (isolated from other services).
   - Added `valkey_acl.txt` creation and automatic cleanup to `Makefile` `compose-check`.
3. **Explicit Non-Root `user:` Directives Across All 9 Services:**
   - Added `user: "65532:65532"` on `reverse-proxy` (retaining `cap_add: [NET_BIND_SERVICE]`), `user: "999:999"` on `postgres`, and `user: "999:999"` on `valkey`. All 9 Compose services now run non-root.
4. **Aligned Contract & Role Assertions:**
   - Updated `kanban/tests/contracts/test_storage_and_url_contracts.py` (`tmpfs` suffix parity checks) and `tests/deploy/test_sec_infra_008.py` line 78 (subset check permitting `valkey_acl` alongside `kanban_app_password` and `master_kek` on `kanban-api`).

## Mapping of Ticket Requirements & Test Proof

| Requirement | Implementation Reference | Automated Proof |
| :--- | :--- | :--- |
| Bounded `noexec,nosuid,nodev,size=` on all `tmpfs` mounts | `docker-compose.yml`, `deploy/compose/docker-compose.yml` (all 9 services) | `tests/deploy/test_sec_infra_010.py::test_sec_infra_010_blocks_executable_unbounded_tmpfs_and_unauth_valkey`, `test_sec_infra_010_tmpfs_size_caps_bounded` |
| Valkey `--aclfile /run/secrets/valkey_acl` + authenticated healthcheck + secret scoping | `docker-compose.yml`, `deploy/compose/docker-compose.yml`, `Makefile` | `tests/deploy/test_sec_infra_010.py::test_sec_infra_010_valkey_acl_and_nonroot_services_configured`, `make compose-check` |
| Explicit non-root `user:` on `reverse-proxy`, `postgres`, `valkey`, and UID-owned `tmpfs` | `docker-compose.yml`, `deploy/compose/docker-compose.yml` | `tests/deploy/test_sec_infra_010.py::test_sec_infra_010_valkey_acl_and_nonroot_services_configured`, `test_sec_infra_010_uid_owned_runtime_tmpfs_and_network_policy_parity` |

## Verification Metrics (`docs/qa/KAN-734/unit-test-results.txt` & `docs/qa/KAN-734/build-check.txt`)
- Required KAN-734 + Storage Contract Suite (`-W error`): **15 passed** (`tests/deploy/test_sec_infra_010.py` + `kanban/tests/contracts/test_storage_and_url_contracts.py`, 0 warnings).
- Compose Hardening & Network Regression Suite (`-W error`): **33 passed** (`test_sec_infra_010.py`, `test_sec_infra_009.py`, `test_sec_infra_008.py`, `test_check_compose_networks.py`, **100%** line+branch coverage on `tests/deploy/test_sec_infra_010.py`, 0 warnings).
- `make compose-check`: exited 0 (`PASS: Docker Compose network isolation and hardening policies verified.`, zero leftover `deploy/secrets` files).
- Static Gates (`docs/qa/KAN-734/build-check.txt` / `docs/qa/KAN-734/build-or-typecheck.txt`): `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, `python -m scripts.check_no_dashes --all`, `python -m scripts.check_compose_networks`, and `python -m scripts.check_docs_taxonomy` all exited 0.
- `docs/qa/KAN-734/changed-files-manifest.txt`: verified via `sha256sum -c` (0 mismatches).
