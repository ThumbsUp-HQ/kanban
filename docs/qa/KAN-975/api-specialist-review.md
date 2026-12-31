# API & CI/CD Supply-Chain Security Specialist Review - KAN-975

**Ticket:** KAN-975 (`[SEC-CICD-005]` Harden CI `ssh-keygen` Shim, OpenVEX Waiver Validation, and Trivy/OSV/Sonar Containers)
**Reviewer:** backend-architect (Native Custom Subagent)
**Branch Commit Audited:** `7edeb5337ed045d2d8418ad443eb857eb7862fcb` (`feat/KAN-975` pre-merge head; target-file SHA-256 digests anchored in `docs/qa/KAN-975/changed-files-manifest.txt`)
**Verdict: APPROVED**

## Executive Summary

All `[SEC-CICD-005]` supply-chain security requirements across all 5 target files (`scripts/ci/bin/ssh-keygen`, `scripts/ci/run_trivy_gate.py`, `scripts/ci/python_dep_audit.py`, `scripts/ci/run_sonar_scan.py`, `security/openvex.json`), all 4 mandatory test suites, and all Round-1 QA-packet completeness items are completely resolved at commit `7edeb5337ed045d2d8418ad443eb857eb7862fcb`. The CI-only `ssh-keygen` shim creates keys atomically (`O_EXCL | O_NOFOLLOW`, `0o600`), rejects unknown `-Y` verbs before touching `-f`, enforces strict `PROTOCOL.sshsig` binary bounds and fail-closed `allowed_signers` option parsing, and drops blind `args[-1]` / `.pub` stripping. Trivy, OSV-Scanner, and SonarQube runners enforce `O_NOFOLLOW` + parent-segment `lstat` containment, trusted `PR_BASE_SHA` OpenVEX loading, exact version-pinned expiring waivers, registry-and-digest scanner pins, `_trusted_db_lock` scan serialization with bounded `flock` timeouts, `docker save` tarball scanning without `/var/run/docker.sock` or PR `--volumes-from`, and read-only capability-dropped container sandboxing.

## Requirement-by-Requirement Verification

1. **Hardened CI-Only `ssh-keygen` Shim (`scripts/ci/bin/ssh-keygen:1-666`) - PASS**
   - Strictly CI-only (`L4`, never copied into runtime container images). `_write_file_exclusive` (`L115-L131`) creates private keys atomically with `os.open(..., os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_NOFOLLOW, 0o600)` + `os.fchmod(fd, 0o600)`, refusing existing private/public keys or symlinks and cleaning up partial files on error (`L456-L488`).
   - `_extract_y_op` and `main` (`L397-L413`, `L647-L662`) reject unknown or missing `-Y` verbs before touching `-f`, never falling through to `_cmd_keygen`.
   - `_read_ssh_str`, `_parse_sig_inner`, and `_parse_sig_file` (`L56-L66`, `L156-L210`) enforce length bounds, `hash_alg == b"sha512"`, `sig_type == b"ssh-ed25519"`, `wire_pk.startswith(SSH_ED25519_HEADER)` with exact length `len(header) + 32`, `len(raw_sig) == 64`, non-empty matching `namespace`, and zero trailing bytes in outer and inner payloads.
   - `_parse_signer_options`, `_parse_allowed_signers`, and `_signer_allows` (`L227-L375`) enforce `namespaces`, `valid-after`, `valid-before`, and `revoked`, failing closed on trailing empty options or unsupported options (`cert-authority`, unknown keys); `_cmd_sign` (`L504-L537`) requires exact positional count `1`, and `_load_privkey` (`L490-L501`) never strips `.pub`.

2. **Trusted `PR_BASE_SHA` OpenVEX, Strict Waivers & Digest-Pinned Scanner Images (`scripts/ci/run_trivy_gate.py:66-86, 175-565, 1070-1175`, `scripts/ci/python_dep_audit.py:24-75, 196-212, 725-810, 977-1002, 1210-1292`, `security/openvex.json:1-31`) - PASS**
   - `read_file_no_symlinks` walks every parent segment via `os.lstat` and opens regular files with `O_NOFOLLOW` + `os.fstat` `S_ISREG` across `uv.lock`, `requirements.txt`, `security/openvex.json`, and `offline_json`.
   - `load_trusted_pr_openvex_bytes` loads `security/openvex.json` from 40-hex `PR_BASE_SHA` via `git show` on `pull_request` runs when `--openvex` is omitted, failing closed in CI if missing.
   - `validate_openvex_document` enforces exact non-wildcard vulnerability IDs (`_SAFE_VULN_ID_RE`), version-pinned `@id == identifiers.purl` (`_VERSIONED_PURL_RE`), and mandatory future timezone-aware ISO-8601 `expiration` (`security/openvex.json:17` set to `"2027-06-30T00:00:00Z"`), while `filter_findings_with_openvex` (`python_dep_audit.py:977-989`) matches strictly on `(finding.vuln_id, finding.normalized_package, finding.version)` without `finding.aliases` expansion.
   - Pins `TRIVY_IMAGE` (`^ghcr\.io/aquasecurity/trivy@sha256:[0-9a-f]{64}$`) and `OSV_SCANNER_IMAGE` (`^ghcr\.io/google/osv-scanner@sha256:[0-9a-f]{64}$`), rejecting `--trivy-image` and `--osv-image` overrides in CI while keeping `python_dep_audit.py` imports and `.forgejo/workflows/ci.yml` CLI flags intact.

3. **DB Lock Ordering & Hardened Scanner Containers (`scripts/ci/run_trivy_gate.py:670-1018`, `scripts/ci/python_dep_audit.py:680-722`, `scripts/ci/run_sonar_scan.py:375-430`) - PASS**
   - Holds `_trusted_db_lock` across both DB refresh and `_execute_scans` (`run_trivy_gate.py:930-958`) with bounded non-blocking `fcntl.flock` timeout (`_acquire_local_flock_with_timeout`).
   - Eliminates `/var/run/docker.sock` mounts by exporting images via `docker save` to private `0o700` temp tarballs scanned with `trivy image --input`, drops `--volumes-from` in `ephemeral-pr` mode (`:ro` in `trusted-push` mode), and enforces `--cap-drop=ALL --security-opt=no-new-privileges:true --pids-limit=512 --read-only --tmpfs /tmp:rw,noexec,nosuid,nodev` across Trivy, OSV, and Sonar containers.

4. **Unit Test Coverage, Offline Gates, Full-Workspace Static Checks & QA Evidence Bounds - PASS**
   - `docs/qa/KAN-975/unit-test-results.txt` (`L1-L165`): pure unfiltered `pytest -q -W error` (`44 passed in 5.04s`, `0` warnings) achieving `98%` on `python_dep_audit.py`, `97%` on `run_sonar_scan.py`, and `98%` on `run_trivy_gate.py` (`TOTAL 98%`), plus verbatim `coverage report -m` on `scripts/ci/bin/ssh-keygen` (`8 passed in 1.91s`, `96%`), `--validate-openvex` (`1 statements`), and `--validate-lock-only` (`122 external packages`), ending with `EXIT_CODE=0`.
   - `docs/qa/KAN-975/build-check.txt` (`L1-L6`): unedited `$ uv run ruff check . scripts/ci/bin/ssh-keygen && uv run ruff format --check . scripts/ci/bin/ssh-keygen && uv run mypy && uv run python -m scripts.check_no_dashes --all` (`4943` formatted, `1944` mypy clean, `EXIT_CODE=0`).
   - `docs/qa/KAN-975/changed-files-manifest.txt` (`14` entries covering all 5 target files, all 4 mandatory test files, and all QA docs), `docs/qa/KAN-975/ui-specialist-review.md` (`N/A - Non-UI Ticket`), and all 14 Turn-1 `file:Lstart-Lend` citations in `docs/qa/KAN-975/message-to-reality-checker.md` (`375` Turn-1 lines `<= 380`) are verified within actual file line bounds (`<= wc -l`).
