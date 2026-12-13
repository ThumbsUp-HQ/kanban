## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `agent/runners/repo_snapshot.py` | `L5-L662` | Primary Source |
| `agent/tests/test_sec_runnr_003.py` | `L1-L363` | Test |

---

# Forensic Proof Packet: KAN-668 (SEC-RUNNR-003)

## Vulnerability Summary & Remediation Mapping

KAN-668 (`SEC-RUNNR-003`, `CWE-636`) closed fail-open regular-file whiteout mounts, case-sensitive secret matching, and intra-archive/on-disk hardlink bypasses in `agent/runners/repo_snapshot.py`:

1. **Fail-Closed Whiteout Mounts (`RoRepoSnapshotManager.generate_nsjail_config`):**
   - **Defect:** `generate_nsjail_config()` previously mounted `fstype: "tmpfs"` onto regular file targets (`.git/config`, `.env`, `*.pem`, `*.key`) with `mandatory: false`, causing Linux `ENOTDIR` to fail silently open.
   - **Fix:** Added `_is_directory_whiteout_target(snapshot_path, clean_target)` (`agent/runners/repo_snapshot.py:L246-L251`) and updated `generate_nsjail_config()` (`L438-L474`) so directory whiteouts (such as `.git/hooks`) mount `fstype: "tmpfs"` (`mode=0000`) with `mandatory: true`, while regular-file whiteouts (such as `.git/config` or explicit file targets) bind-mount `src: "/dev/null"` (`is_bind: true`, `rw: false`, `MS_BIND,MS_RDONLY,MS_NODEV,MS_NOSUID,MS_NOEXEC`) with `mandatory: true`. Zero `mandatory: false` directives remain.

2. **Case-Insensitive Secret Discovery (`discover_whiteout_targets`):**
   - **Defect:** `discover_whiteout_targets()` used case-sensitive `startswith(".env")` and `fnmatch`, missing `.ENV`, `*.PEM`, `*.KEY`, and `.ENV*/` directories.
   - **Fix:** Added `_is_secret_filename` (`L218-L221`) and `_is_secret_dirname` (`L224-L226`) using `.lower()` matching for `.env*`, `*.pem`, and `*.key` files and `.env*` directories, wired into `discover_whiteout_targets()` (`L286-L292`).

3. **Intra-Archive & On-Disk Hardlink Neutralization (`RoRepoSnapshotManager.materialize`):**
   - **Defect:** `tarfile.data_filter` permitted intra-archive hardlinks (`LNKTYPE`) aliasing secret file inodes under non-secret filenames, and `RoRepoSnapshotManager` did not sweep hardlink aliases.
   - **Fix:**
     - Added `_extract_tar_snapshot(tar_bytes, staging_dir)` (`L229-L243`, called at `L369`) rejecting `member.islnk()` (intra-archive hardlinks) and `member.issym()` (symlinks) prior to `tarfile.data_filter` extraction.
     - Added `_collect_hardlinked_inodes` (`L94-L107`) and `_sweep_hardlink_aliases` (`L109-L124`) inside `_purge_discovered_secret_files` (`L127-L169`, called at `L380-L387`) so any on-disk file sharing `(st_dev, st_ino)` with a discovered secret file or `.env*` directory is also unlinked and recorded in `self.purged_hardlink_aliases` before `chmod(0o555)`.

## Verification Summary

- **Feature Suite (`-W error`):** `agent/tests/test_sec_runnr_003.py` - 6/6 passed, 0 warnings.
- **Local CLI Validation:** `python -m agent.cli validate-transition --agent-config examples/agents/agy-gate.yaml --ticket-file examples/tickets/kan-142.yaml --repo-path . --from-state "In Review" --to-state "Done" --cassette tests/fixtures/ai/cli_agy_approve.yaml` - exited 0 (`Valid: true`, `decision: approve`).
- **Full Agent + Security Regression Suite:** `agent/tests/` + `tests/security/test_stride_cli_pipe_injection.py` - 1045/1045 passed; `agent/runners/repo_snapshot.py` coverage **97%** (250 statements, 4 missed, 108 branches, 5 partial).
- **Static Gates:** `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, `python -m scripts.check_no_dashes --all` - all exited 0 (`docs/qa/KAN-668/build-check.txt` and `docs/qa/KAN-668/build-or-typecheck.txt`).
- **Non-UI / Non-API Declarations:** `ui-specialist-review.md` and `api-specialist-review.md` marked `N/A - Non-UI / Non-API Internal Ticket`.
