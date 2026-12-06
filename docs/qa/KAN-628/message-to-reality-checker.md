# Verification Packet: KAN-628 - CLI Workbench Production Parity & Delivery Verifier Hardening

## Summary of Changes
1. **Production Context Parity (`agent/cli_commands/validate_transition.py`):** `_parse_ticket_file` extracts optional `comments` and `verification_proof`, wiring `issue["comments"]`, `execution["verification_proof"]`, `run_agent_config["verification_proof"]`, and `run_agent_config.setdefault("to_state", execution["to_state"])` so `* -> Done` CLI runs deterministically execute pre-loop `_verify_repo_proof`.
2. **Unconditional `cited_files` Serialization (`validate_transition.py`, `kb-validate-transition-report-v1.json`):** `transition_details.verdict.cited_files` (`list[str]`, including `[]`) is always serialized and validated in `kb-validate-transition-report-v1.json`.
3. **Byte-Exact `--verify-tool-delivery` & `--direct-tool` Parity (`validate_transition.py`):** Applies `_INVISIBLE_CHARS_RE` (UTF-8 BOM `\ufeff`, ZWJ `\u200d`) and `delimiter` redaction before `scrub_transcript_text`, snapshots and zeroizes `eph_buf = bytearray(ctx.ephemeral_token)` so `(ephemeral_token, verdict_nonce)` scrubbing matches `TranscriptCollector`, accounts `repo_view_image` text bytes in `turn_bytes[turn_index]`, independently verifies both `image_sha256` and `IMAGE_ATTACHED` `delivered_sha256`, and verifies `duplicate_call_short_circuit`, `call_budget_exhausted`, and `RepoToolPolicyError` entries.

## Verification Evidence
- **Unit Tests & Coverage (`docs/qa/KAN-628/unit-test-results.txt`):** `agent/tests/cli/` passes (`0` failures) with **`96%` coverage** on `agent/cli_commands/validate_transition.py` (`>=95%` mandate satisfied).
- **Lint, Format, Mypy, Layer Contracts, Dash Hygiene & Migrations (`docs/qa/KAN-628/build-or-typecheck.txt`):** `make check` exited `0` (`ruff`, `mypy`, `lint-imports`, `check_no_dashes --all`, `check-migrations --static-only`).
- **Visual Proof:** `N/A - Non-UI Ticket` (confirmed in `docs/qa/KAN-628/ui-specialist-review.md`).
- **Specialist Approvals:** Unconditional `APPROVED` in both `docs/qa/KAN-628/api-specialist-review.md` and `docs/qa/KAN-628/ui-specialist-review.md`.
