# KAN-975 Verification Packet (SEC-CICD-005)

Ticket: `KAN-975` (`[SEC-CICD-005] Harden CI ssh-keygen Shim, OpenVEX Waiver Validation, and Trivy/OSV/Sonar Containers`)
Branch: `feat/KAN-975` (forked from `630b52503`)

## Turn-1 Primary Source Files

- `security/openvex.json` (L1-L31)
- `scripts/ci/run_sonar_scan.py` (L375-L420)
- `scripts/ci/run_trivy_gate.py` (L66-L86)
- `scripts/ci/run_trivy_gate.py` (L228-L270)
- `scripts/ci/run_trivy_gate.py` (L670-L750)
- `scripts/ci/run_trivy_gate.py` (L755-L830)
- `scripts/ci/bin/ssh-keygen` (L115-L131)
- `scripts/ci/bin/ssh-keygen` (L156-L210)

Turn-1 line total: `370` lines (`<= 380`).

## Summary of Changes

1. **Hardened CI-Only `ssh-keygen` Shim (`scripts/ci/bin/ssh-keygen`, `scripts/tests/test_ci_ssh_keygen.py`):**
   - Documented as strictly CI-only (`L4`). Creates private keys atomically with `os.open(..., os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_NOFOLLOW, 0o600)` plus `os.fchmod(fd, 0o600)` (`_write_file_exclusive`, `L115-L131`), refuses overwriting existing `.pub`/private keys or symlinks, and cleans up partial key files on failure.
   - Rejects unknown or missing `-Y` verbs in `_extract_y_op` / `main` (`L397-L413`, `L647-L662`) before touching `-f`, never falling through to `_cmd_keygen`.
   - Enforces bounds checks in `_read_ssh_str` (`L56-L66`), exact armor headers and strict base64 decoding, `hash_alg == b"sha512"`, `sig_type == b"ssh-ed25519"`, `wire_pk.startswith(SSH_ED25519_HEADER)` with exact length `len(header) + 32`, `len(raw_sig) == 64`, non-empty matching namespace, and zero trailing bytes in both outer blob and `sig_inner` (`_parse_sig_inner`, `_parse_sig_file`, `L156-L210`).
   - Enforces `namespaces`, `valid-after`, `valid-before`, and `revoked` in OpenSSH `allowed_signers`, failing closed on trailing empty options or any unsupported option such as `cert-authority` (`L227-L375`).
   - Removed blind `args[-1]` parsing in `_cmd_sign` (`_extract_positionals`, requiring exact count `1`) and removed silent `.pub` stripping in `_load_privkey` (`L490-L537`). All file reads use `O_NOFOLLOW` + regular-file + bounded size checks (`_read_file_nofollow`).
2. **Trusted OpenVEX, Strict Waivers, and Pinned Scanner Images (`scripts/ci/run_trivy_gate.py`, `scripts/ci/python_dep_audit.py`, `security/openvex.json`):**
   - Added pure-`pathlib` `norm_abs_path` and symlink-free `read_file_no_symlinks` (`O_NOFOLLOW` + parent segment `lstat` walk + regular-file + bounded read) used across `uv.lock`, `requirements.txt`, `security/openvex.json`, and `offline_json`.
   - Added `load_trusted_pr_openvex_bytes` loading `security/openvex.json` from regex-validated `PR_BASE_SHA` via `git show` on `pull_request` events when `--openvex` is not explicitly provided, failing closed in CI (`CI=true`/`GITHUB_ACTIONS=true`) if neither `--openvex` nor `PR_BASE_SHA` is supplied.
   - Required exact non-wildcard vulnerability IDs, version-pinned `purl` equality with `@id`, and mandatory future timezone-aware ISO-8601 `expiration` timestamps (updated `security/openvex.json:17` with `"expiration": "2027-06-30T00:00:00Z"`). Dropped `finding.aliases` expansion in `filter_findings_with_openvex` so only exact `finding.vuln_id` matches waive findings.
   - Pinned `TRIVY_IMAGE` strictly to `^ghcr\.io/aquasecurity/trivy@sha256:[0-9a-f]{64}$` and `OSV_SCANNER_IMAGE` strictly to `^ghcr\.io/google/osv-scanner@sha256:[0-9a-f]{64}$`, rejecting `--trivy-image` and `--osv-image` overrides when `CI=true` or `GITHUB_ACTIONS=true`. Preserved all exported symbols imported by `python_dep_audit.py` and `.forgejo/workflows/ci.yml` CLI parity (did not modify `.forgejo/workflows/ci.yml`).
3. **Lock Ordering and Container Hardening (`scripts/ci/run_trivy_gate.py`, `scripts/ci/python_dep_audit.py`, `scripts/ci/run_sonar_scan.py`):**
   - Held `_trusted_db_lock` across both DB refresh and `_execute_scans` (`run_trivy_gate.py:930-958`), with non-blocking bounded-timeout `fcntl.flock` (`_acquire_local_flock_with_timeout`, `O_NOFOLLOW` lockfile creation `0o600`) matching the hardened Docker lock container.
   - Eliminated `/var/run/docker.sock` mounting in PR and default scan runs by exporting images via `docker save` to private `0o700` temp tarballs and scanning with `trivy image --input` (cleaned up in `finally`), and dropped `--volumes-from` in `ephemeral-pr` mode in both `run_trivy_gate.py` and `python_dep_audit.py`.
   - Added `--cap-drop=ALL --security-opt=no-new-privileges:true --pids-limit=512 --read-only --tmpfs /tmp:rw,noexec,nosuid,nodev` (plus `,size=64m` in OSV) to Trivy, OSV, and Sonar scanner `docker run` invocations, read-only `--volumes-from <cid>:ro` in `trusted-push` mode, and `-v <root>:/usr/src:ro` with `-Dsonar.working.directory=/tmp/scannerwork` and `-Dsonar.userHome=/tmp/.sonar` in Sonar.

## Verification Proof Artifacts

- `docs/qa/KAN-975/unit-test-results.txt` - unedited output of `uv run pytest scripts/tests/test_trivy_gate.py scripts/tests/test_python_dep_audit.py scripts/tests/test_sonar_scan.py scripts/tests/test_ci_ssh_keygen.py -q -W error --cov=scripts.ci.run_trivy_gate --cov=scripts.ci.python_dep_audit --cov=scripts.ci.run_sonar_scan --cov-branch --cov-report=term-missing` (`44 passed in 5.10s`, `TOTAL 98%`: `python_dep_audit.py` `98%`, `run_sonar_scan.py` `97%`, `run_trivy_gate.py` `98%`), plus `--validate-openvex` (`1 statements`) and `--validate-lock-only` (`122 external packages`). Separate branch coverage run on extensionless `scripts/ci/bin/ssh-keygen` via `coverage run --branch --include='*/scripts/ci/bin/ssh-keygen'` reported `96%` (`7 passed`, `16` missed lines out of `517`). Adjacent workflow/security tests (`kanban/tests/security/test_pillow_imagemath_forbidden.py`, `scripts/tests/test_ci_workflow.py`) passed `30 passed in 6.81s`.
- `docs/qa/KAN-975/build-check.txt` - unedited full-repo `uv run ruff check .` (`All checks passed!`), `uv run ruff format --check .` (`4940 files already formatted`), `uv run mypy` (`Success: no issues found in 1944 source files`), and `uv run python -m scripts.check_no_dashes --all` (exit `0`). Separate `uv run ruff check scripts/ci/bin/ssh-keygen && uv run ruff format --check scripts/ci/bin/ssh-keygen` passed cleanly.
- `docs/qa/KAN-975/ui-specialist-review.md` - literal `N/A - Non-UI Ticket`.
- `docs/qa/KAN-975/git-diff.patch` - full commit-scoped diff excluding `docs/qa/` (`3821` lines; not listed in Turn-1 primary sources).
