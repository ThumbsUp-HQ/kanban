# API and Backend Specialist Review: KAN-628 and KAN-629

- **Reviewer:** `backend-architect` (`cce2cd01-9508-4102-8ce2-bff346b67aac`, Native Read-Only Specialist Audit)
- **Audited `main` Commit:** `4f9ad71b2e3ec0e9bf42109503233d4226ea4799` (merging KAN-628 `d15f28d6` and KAN-629 `eb54dd0f`, plus `worker.py` lightweight import decoupling)
- **Overall Verdict:** **APPROVED** (`KAN-628: APPROVED`, `KAN-629: APPROVED`)

---

## 1. KAN-628 - CLI Workbench Parity, Pre-Loop Proof Wiring, and Byte-Exact Delivery Verification

- **Verdict:** **APPROVED**
- **Audited Files:** `agent/cli_commands/validate_transition.py`, `agent/schemas/kb-validate-transition-report-v1.json`, `agent/tests/cli/test_validate_transition_forensics.py`
- **Key Verifications:**
  1. **Ticket Comments & Pre-Loop `verification_proof` Parity:** `_parse_ticket_file` extracts optional `comments` and `verification_proof`, wiring `issue["comments"]`, `execution["verification_proof"]`, `run_agent_config["verification_proof"]`, and `run_agent_config.setdefault("to_state", execution["to_state"])` so `* -> Done` CLI runs deterministically execute `_verify_repo_proof` pre-loop identically to `GateWorkerRunner`.
  2. **Unconditional `cited_files` Serialization & Schema Contract:** `verdict_dict["cited_files"] = verdict_cited` (`[]` when empty) is always serialized and required in `kb-validate-transition-report-v1.json` (`transition_details.verdict.required`), while keeping `grade` optional for non-RC/CLI-pipe runs.
  3. **Byte-Exact Sanitization, 64 KiB Turn Cap & Dual Image Hash Parity:** Both `_handle_direct_tool` and `_verify_tool_delivery` strip `_INVISIBLE_CHARS_RE` (UTF-8 BOM `\ufeff`, ZWSP, ZWJ) and redact `delimiter` prior to `scrub_transcript_text`, track `turn_bytes` across mixed `repo_read_file` + `repo_view_image` turns, verify both `image_sha256` and `IMAGE_ATTACHED` `delivered_sha256` independently, and handle `duplicate_call_short_circuit`, `call_budget_exhausted`, and `RepoToolPolicyError` entries deterministically.
  4. **Volatile Secret Zeroization:** Snapshots `eph_buf = bytearray(ctx.ephemeral_token)` before `InAppSdkHarness.run()` destroys `ctx.ephemeral_token` and overwrites every byte of `eph_buf` with `0` in `finally:`.
  5. **Test & Coverage Proof:** `104` CLI tests passing with **`96%` coverage** on `agent/cli_commands/validate_transition.py`.

---

## 2. KAN-629 - Verdict Schema/Grade Bypass Closure, Multi-Turn Vision Retention, Duplicate-Call Circuit Breaker, and URL Scrubber Hardening

- **Verdict:** **APPROVED**
- **Audited Files:** `agent/harnesses/in_app_sdk.py`, `agent/harnesses/context_compressor.py`, `agent/gates/worker.py`, `kanban/security/scrubber.py`, `agent/tests/harnesses/test_verdict_loop_and_vision_hardening.py`, `kanban/tests/security/test_scrubber.py`
- **Key Verifications:**
  1. **Zero-Bypass Reality-Checker Grade Enforcement:** `StrictRcVerdictSchema(StrictVerdictSchema)` marks `grade: VerdictGrade` and `cited_files: list[str]` required (`required: ["decision", "reason_markdown", "cited_files", "grade"]` in `clean_ollama_schema`) for `is_rc_agent=True` while preserving `StrictVerdictSchema` / `kb-transition-verdict-v1.json` compatibility. `_apply_rc_grade_policy` and `_normalize_and_validate_verdict` close `decision == "approve"` + `grade is None` across all 3 `InAppSdkHarness` paths, paired with cross-harness `_enforce_rc_passing_grade` in `GateWorker.handle_dispatch`.
  2. **Pre-Final `cited_files` Preservation:** Extracts `cited_files` in `_extract_pre_final_verdict`, merges `fallback_cited_files` when `FINAL VERDICT TURN` emits `[]`, and unconditionally writes `raw_dict["cited_files"] = list(parsed_obj.cited_files)`.
  3. **Multi-Turn Screenshot Retention Under Watermark:** Passes `always_evict_prior_images=False, keep_recent_image_turns=MAX_IMAGES_PER_TURN` (`4`) so multi-turn UI screenshots remain intact through `FINAL VERDICT TURN` under `watermark_tokens` and `max_images_per_turn`.
  4. **Canonical Duplicate-Call Short-Circuit & 2-Turn Circuit Breaker:** Canonicalizes validated tool args and normalized paths, short-circuits prior-turn uncompressed duplicates (`duplicate_call_short_circuit`), allows retries after compression or transient `turn_output_budget_reached`, and trips `loop_circuit_breaker_tripped = True` after 2 consecutive all-duplicate turns.
  5. **Honest Prompting & Markdown/Code-Safe URL Scrubbing:** Clarifies `HARDENED_GATE_PREAMBLE`, gates MCP read-tool claims on `mcp_toolkit.is_configured`, and updates `_RE_SIGNED_URL_SECRET` + `_replace_signed_url_secret` to stop at backticks/`<>` and peel only unmatched trailing `)` / `]` and trailing `.,;:`.

**Final Determination:** **APPROVED** (`KAN-628` & `KAN-629`).
