# API & CLI Architecture Specialist Review - KAN-846

- **Ticket:** `KAN-846` (`[KB-QA-WAVE-VERIFIER] Add Deterministic Wave QA Packet Verifier & Atomic Shared-File Manifest Refresh CLI (kanban-ctl verify-qa-packets)`)
- **Status:** APPROVED

## 1. Layered Architecture & Import-Linter Contract

- Shared verifier primitives reside in `kanban/ops/qa_packet_verifier.py` (`L1-L1979`), exposing containment, symlink-walk, bounded regular-file I/O, PNG IHDR inspection, specialist approval detection, unit/build output validators, Turn-1 primary source validation, placeholder scanning, zero-echo secret scanning, and atomic manifest refresh.
- Both `kanban/cli/verify_qa_packets.py` (`L1-L392`, registered in `kanban/cli/ctl.py` `L27, L122`) and `agent/qa_validator/bundle_inspector.py` (`L19-L55`) import cleanly from `kanban.ops.qa_packet_verifier` with zero upward layer violations (`uv run lint-imports`: `2 kept, 0 broken`).
- `is_secret_repo_path` in `kanban/ops/qa_packet_verifier.py` (`L354-L380`) maintains full parity with `agent.tools.repo_path_guard.is_secret_repo_path` without importing `agent`.

## 2. Security & POSIX Containment Audit

- **Full Intermediate Segment Symlink Walk:** `check_no_symlink_segments` (`qa_packet_verifier.py:L405-L450`) and `resolve_contained_repo_path` (`L511-L567`) walk and `os.lstat()` every directory segment from `--repo-root` down through `docs/`, `docs/qa/`, `docs/qa/<KEY>/`, `screenshots/`, and every target file, failing closed with `PROOF_SYMLINK_ESCAPE` (exit `2`).
- **Descriptor Safety & Bounded Reads:** `open_regular_file_nofollow` (`L570-L601`) and `read_regular_bytes_bounded` (`L604-L645`) open with `os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK`, check `stat.S_ISREG(os.fstat(fd).st_mode)` before reading (preventing FIFO/device hangs), and enforce a `16 MiB` (`16_777_216 + 1`) read cap.
- **Zero-Echo GH013 Secret Detector:** `scan_text_for_zero_echo_secrets` (`L1066-L1099`) combines `outbound_secret_scrubber` with concatenated explicit regex detectors (`ghp_`, `github_pat_`, `glpat-`, `AKIA`/`ASIA`, `AIza`, `sk-`/`rk_`, `xoxb-`/`xoxp-`, `kb_*`, `AGE-SECRET-KEY-1`, PEM private key headers), outputting ONLY `(rel_path, line_number, rule_id, sha256_prefix_8)` and never storing or printing matched secrets.
- **Atomic Manifest Refresh:** `refresh_manifest_atomically` (`L1118-L1147`) writes via `NamedTemporaryFile(dir=packet_dir, delete=False)` + `chmod 0o644` + `replace()` with `finally` temp cleanup.

## 3. CLI & JSON Schema Contract

- `kanban-ctl verify-qa-packets` supports positional `TICKETS`, `--tickets`, `--changed` (default), `--all-bundles`, `--allow-empty`, `--repo-root`, `--qa-root` (confined to `--repo-root`), `--refresh-manifests`, `--check-line-ranges` / `--no-check-line-ranges`, and `--json-out <PATH|->` (`schema_version: 1`, `ok`, `summary`, `packets`).
- Deterministic exit codes: `0` pass, `1` packet check failure, `2` usage/empty/containment error.

**Verdict:** APPROVED
