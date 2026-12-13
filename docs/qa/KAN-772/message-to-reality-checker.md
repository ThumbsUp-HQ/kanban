## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/tests/workflows/test_ci_and_slsa_attestation_gates.py` | `L740-L1083` | Test |
| `kanban/tests/workflows/test_sec_sndbx_002.py` | `L1-L802` | Test |
| `kanban/workflows/attestation_gate.py` | `L13-L40, L54-L62, L66-L76, L101-L587, L614-L708` | Primary Source |
| `kanban/workflows/engine.py` | `L33-L1470` | Primary Source |

---

# Forensic Orientation for Reality-Checker (KAN-772 / SEC-SNDBX-002)

## Summary of Hardening Changes
- `kanban/workflows/attestation_gate.py`:
  - Enforced fail-closed `ProjectRepoBinding` ownership validation (`_extract_repo_identity`, `_resolve_ci_target`, `_repo_binding_matches`) before any DNS resolution or HTTP egress. `ci_run_url` must match a configured binding's normalized host, port (respecting HTTPS custom ports vs SSH 443 expectation), and `owner/repo` path; unbound URLs or missing bindings return `CI_REPO_BINDING_MISMATCH`.
  - Replaced unpinned `httpx.AsyncClient(timeout=10.0).get(api_url)` calls with DNS-pinned literal IP transport (`_resolve_and_build_pinned_request` + `_fetch_ci_json`): resolves the actual API host (e.g. `api.github.com` for GitHub, `gitlab.com` for GitLab, bound host for Forgejo), rejects non-global/rebinding IPs (`SSRF_TARGET_BLOCKED`), connects directly to the literal `pinned_ip` URL (`https://<ip>:<port><path>`), sets the original `Host` header, preserves TLS SNI via `extensions={"sni_hostname": target.api_host}`, and sets `follow_redirects=False` and `trust_env=False`.
  - Enforced non-empty `head_sha` / `sha` equality across ALL providers (`_evaluate_github_response`, `_evaluate_gitlab_response`, `_evaluate_forgejo_response`) and validated `head_sha` syntax (`^[0-9a-f]{7,64}$`) before path construction.
  - Enforced fail-closed air-gap checks inside `verify_live_ci_check_run` via `bool(air_gap_mode) or resolve_air_gap_mode(get_settings())`.
- `kanban/workflows/engine.py`:
  - Initialized `TransitionEngine.__init__` and `TransitionEngine.request_transition` `air_gap_mode` (`bool | None = None`) via `resolve_air_gap_mode(get_settings())` (ORed with any explicit `True`), eliminating the default `False` bypass across `transitions.py`, `issue_move.py`, `issues.py`, and `workflow_service.py`.
  - Updated `_evaluate_deterministic_gates` (`ci_check_run` branch) to load `ProjectRepoBinding.remote_url` for `issue.project_id` (failing closed with `409 PROVENANCE_ATTESTATION_FAILED` / `CI_REPO_BINDING_MISMATCH` if missing), combine `WorkspaceSettings.air_gap_mode` with `self.air_gap_mode` and `resolve_air_gap_mode(get_settings())`, pass `allowed_repo_urls` and `effective_air_gap` to `verify_live_ci_check_run`, and record forensic rejection telemetry if `AIR_GAP_EGRESS_BLOCKED` (`403`) is raised.
- Tests:
  - Added `kanban/tests/workflows/test_sec_sndbx_002.py` covering all 4 mandatory test groups (authorized pinned GitHub/GitLab/Forgejo flows, `SEC-SNDBX-002` exploit vectors, air-gap/hookless/SLSA parity, and boundary/malformed input resilience).
  - Updated direct `verify_live_ci_check_run` unit tests in `kanban/tests/workflows/test_ci_and_slsa_attestation_gates.py` to supply `allowed_repo_urls` and Forgejo `sha` so fail-closed `SEC-SNDBX-002` validation applies uniformly.

## Evidence Packet Map (`docs/qa/KAN-772/`)
- `git-diff.patch`: Scoped strictly against `fix/KAN-771-workflow-gate-bypasses` across the 4 modified/added code and test files.
- `unit-test-results.txt`: Raw outputs of `test_sec_sndbx_002.py -W error -v` (`4 passed`), `test_sec_sndbx_002.py kanban/tests/sandbox/ -q` (`96 passed`), and full `kanban/tests/workflows/ -q` (`142 passed`, `attestation_gate.py` 96%, `engine.py` 96%, `test_sec_sndbx_002.py` 97%, `TOTAL` 96%).
- `build-check.txt` / `build-or-typecheck.txt`: Full static gate output (`ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, `check_no_dashes --all`, exit code `0`).
- `ui-specialist-review.md` / `api-specialist-review.md`: `N/A - Non-UI / Non-API Internal Ticket`.
- `changed-files-manifest.txt`: SHA-256 manifest verified via `sha256sum -c`.
