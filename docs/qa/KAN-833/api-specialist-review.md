# API Specialist Review: KAN-833

- **Reviewer:** Backend & Platform Metadata Specialist Review
- **Ticket:** `KAN-833` (`[KB-TRUST-VERSION-OCI-01] SemVer Build Metadata, OCI Container Annotations & Root SECURITY.md Governance Policy`)
- **Branch:** `feat/kan-833` (base `843746d3`)
- **Status:** **APPROVED**

## Scope & Files Audited
- `kanban/ops/build_info.py` (`L10-L35`, `L98-L169`)
- `Dockerfile` (`L28-L43`)
- `SECURITY.md` (`L1-L42`)
- `kanban/tests/util/test_build_info_semver.py` (`L1-L345`)
- `docs/qa/KAN-833/git-diff.patch`
- `docs/qa/KAN-833/unit-test-results.txt`
- `docs/qa/KAN-833/build-check.txt`

## Technical & Security Evaluation
1. **Strict SemVer Validation & Precedence (`kanban/ops/build_info.py`):**
   - `normalize_semver_tag(raw: str) -> str` enforces a strict 64-character upper bound (`MAX_SEMVER_LEN = 64`), rejects ASCII/C1 control characters and UTF-16 surrogates (`0xD800-0xDFFF`) before trimming, strips at most one leading `v`, and validates against strict SemVer 2.0.0 (`^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?\Z`).
   - `resolve_platform_version(cwd: Path | None = None) -> str` implements exact 3-tier precedence: (1) non-empty `KB_VERSION` validated via `normalize_semver_tag`, (2) exact annotated/lightweight SemVer release tag on `HEAD` via `git describe --tags --exact-match HEAD` matching `^v?(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(?:-rc\.[1-9][0-9]*)?\Z`, and (3) `0.<KB_RELEASE_VERSION>.<git_commit_count>` fallback for untagged or non-SemVer tagged commits (such as `pentest-baseline-2026-11-19`).
   - Empty `KB_VERSION=""` (the default `ENV KB_VERSION=${KB_VERSION}` in `Dockerfile`) cleanly falls through to Git tag / dev fallback, while non-empty malformed or CRLF/surrogate `KB_VERSION` fails closed with `ValueError`.
   - `get_build_info()` propagates the resolved version identically to `BuildInfo.version` and `BuildInfo.openapi_version` without altering OpenAPI route paths or schema contracts.
2. **OCI Container Annotations (`Dockerfile`):**
   - `runtime-slim` declares `ARG KB_VERSION=""` and `ENV KB_VERSION=${KB_VERSION}` alongside `KB_GIT_COMMIT`, `KB_BUILD_TIMESTAMP`, and `KB_GIT_COMMIT_COUNT`, plus all 8 standard `org.opencontainers.image.*` labels inherited by `agent-runner`, `sandbox`, and `standalone`.
3. **Root Security Policy (`SECURITY.md`):**
   - Exposes `/SECURITY.md` for GitHub Security Policy discovery and supply-chain scanners, specifying `latest stable SemVer tag`, private reporting (`security@hackedyour.info`), 24-hour acknowledgment SLA, scope summary (`FORCE RLS`, `AAL2`, `MCP`, Wasm/`nsjail`), and link to `./docs/SECURITY.md` with zero RFC-1918 leaks or forbidden dashes.

## Verification Evidence
- `unit-test-results.txt`: `55 passed in 3.68s` (`-W error`), `100%` branch+statement coverage on `kanban/ops/build_info.py` (`128` stmts, `36` branches, `0` missed).
- `build-check.txt`: `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, `scripts.check_no_dashes`, `scripts.check_docs_taxonomy`, and `check-migrations --static-only` all exited `0`.
