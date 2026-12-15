## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `Dockerfile` | `L26-L44` | Primary Source (`ARG/ENV KB_VERSION` + 8 OCI `org.opencontainers.image.*` labels in `runtime-slim`) |
| `kanban/ops/build_info.py` | `L10-L35, L98-L169` | Primary Source (`normalize_semver_tag`, `_resolve_exact_git_tag`, `resolve_platform_version`) |
| `SECURITY.md` | `L1-L42` | Primary Source (Root vulnerability disclosure & governance policy) |
| `kanban/tests/util/test_build_info_semver.py` | `L1-L345` | Test (Positive, Git tag fallback, Negative/Security, Contract/Boundary, full resolver coverage) |

---

# Verification Packet for KAN-833 (`KB-TRUST-VERSION-OCI-01`)

- **UI Scope Note:** `N/A - Non-UI Ticket` (Build Metadata, Dockerfile OCI Annotations & Root Governance Policy; zero `kanban/web/` modifications).
- **Base Commit:** `843746d3` (`feat/kan-833`)
- **Dual Specialist Reviews:** `docs/qa/KAN-833/api-specialist-review.md` (`APPROVED`) and `docs/qa/KAN-833/ui-specialist-review.md` (`N/A - Non-UI Build Metadata, Dockerfile & Governance Policy Ticket`).

## Scoped Definition of Done Traceability

| DoD Criterion | Implementation & Line Mapping (`git-diff.patch` / Source) | Verification Evidence |
| :--- | :--- | :--- |
| **1. `kanban/ops/build_info.py` SemVer Resolution & Validation** | `git-diff.patch` `L76-L185` (`kanban/ops/build_info.py` `L10-L35, L98-L169`): implements `normalize_semver_tag(raw: str) -> str` (rejects `> 64` chars, control chars, UTF-16 surrogates, and non-SemVer strings with `ValueError`; strips optional leading `v`) and `resolve_platform_version(cwd: Path \| None = None) -> str` (1. `KB_VERSION` env, 2. `git describe --tags --exact-match HEAD` matching `^v?(0\|[1-9][0-9]*)\.(0\|[1-9][0-9]*)\.(0\|[1-9][0-9]*)(?:-rc\.[1-9][0-9]*)?\Z`, 3. `0.<KB_RELEASE_VERSION>.<git_commit_count>` fallback). | `docs/qa/KAN-833/unit-test-results.txt` (`55 passed in 3.68s`, `-W error`, `100%` coverage on `kanban/ops/build_info.py`). |
| **2. `Dockerfile` OCI Annotations & `KB_VERSION`** | `git-diff.patch` `L1-L27` (`Dockerfile` `L28-L43`): declares `ARG KB_VERSION=""`, `ENV KB_VERSION=${KB_VERSION}`, and all 8 `org.opencontainers.image.*` labels (`title`, `description`, `url`, `source`, `licenses`, `version`, `revision`, `created`) in `runtime-slim`, inherited by `agent-runner`, `sandbox`, and `standalone`. | `test_dockerfile_oci_annotations_and_kb_version_contract` in `kanban/tests/util/test_build_info_semver.py` `L189-L230` (`PASSED`). |
| **3. Root `SECURITY.md` Policy Discovery** | `git-diff.patch` `L28-L75` (`SECURITY.md` `L1-L42`): documents `latest stable SemVer tag`, private reporting (`security@hackedyour.info`), zero public issue filing, 24-hour SLA, scope (`FORCE RLS`, `AAL2`, `MCP`, Wasm/`nsjail`), and link to `./docs/SECURITY.md` with zero em/en-dashes and zero RFC-1918 leaks. | `test_root_security_md_policy_and_hygiene_contract` in `kanban/tests/util/test_build_info_semver.py` `L233-L256` (`PASSED`), plus `scripts.check_no_dashes` (`exit 0`). |
| **4. Unit Tests (`>=95%` coverage) & Build/Lint Clean** | `git-diff.patch` `L186-L536` (`kanban/tests/util/test_build_info_semver.py` `L1-L345`): implements Positive, Git tag fallback, Negative/Security, Boundary, and Contract tests plus full auxiliary resolver coverage. | `docs/qa/KAN-833/unit-test-results.txt` (`55 passed`, `kanban/ops/build_info.py` `100%`, `test_build_info_semver.py` `98%`, TOTAL `99%`) and `docs/qa/KAN-833/build-check.txt` (`ruff`, `mypy`, `lint-imports`, `check_no_dashes`, `check_docs_taxonomy`, `check-migrations` all `EXIT_CODE=0`). |
| **5. Forensic Proof Packet & Integrity Manifest** | `docs/qa/KAN-833/` contains `git-diff.patch`, `unit-test-results.txt`, `build-check.txt`, `api-specialist-review.md`, `ui-specialist-review.md`, `message-to-reality-checker.md`, and `changed-files-manifest.txt`. | Verified with `sha256sum -c docs/qa/KAN-833/changed-files-manifest.txt` (`OK` on all files). |
