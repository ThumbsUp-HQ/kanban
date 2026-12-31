# Backend & API Specialist Review - KAN-970 (`[SEC-AISPK-001]`)

- **Ticket:** `KAN-970` (`[SEC-AISPK-001]` Scrub Secrets Pre-Truncation in Sparkle and Enforce Air-Gap, Residency Lock, and Rate Limits)
- **Reviewer:** backend-architect (Native Custom Subagent); security-engineer concurrence: APPROVED
- **Verdict: APPROVED**
- **Branch Commit Audited:** `03b2c102e0cb3be285f968202da5f74ececb8a9d` (`feat/KAN-970` pre-merge head; target-file SHA-256 digests anchored in `docs/qa/KAN-970/changed-files-manifest.txt`)

## 1. Round-2 Delta Verification (All Round-1 Findings Resolved)

1. **HTTPS `ollama` and `air_gap_mode=True` Local/Private CIDR Enforcement (`kanban/ai_config/service.py:290-315`, `1461-1495`):**
   - `_check_air_gap` (`service.py:299-303`) rejects non-local `ollama` `base_url` values under `air_gap_mode=True` (`AirGapViolation(..., code="AIR_GAP_EGRESS_DENIED")`) while preserving default `None`/empty `http://127.0.0.1:11434` configs.
   - `probe_provider` (`service.py:1461-1495`) sets `require_local = not is_https or norm_kind == "ollama" or air_gap_mode is True`, enforces `allowed_cidrs = LOCAL_AND_PRIVATE_CIDRS` plus `is_local_or_private_ip(pinned_ip)` for HTTP and HTTPS probes, and maps non-`ollama` air-gap CIDR rejections to `AIR_GAP_EGRESS_DENIED`. Regression tests (`kanban/tests/ai_config/test_service.py:1856-1896`) prove zero outbound sockets on DNS rebinding to public IPs.
2. **6to4 & Teredo Private-LAN Unwrap Denial (`kanban/ai_config/net_guard.py:131-157`):** `is_hard_denied` blocks `(*HARD_DENIED_NETWORKS, *PRIVATE_LAN_NETWORKS)` across embedded 6to4 and Teredo addresses alongside NAT64 (`test_service.py:1899-1907`).
3. **Complete QA Proof Packet (`docs/qa/KAN-970/`):** `unit-test-results.txt` (`L303-L326`) executes the offline `kanban-agent validate-sparkle --provider fixture --cassette ...` CLI (`VALIDATE_SPARKLE_EXIT=0`); `changed-files-manifest.txt` anchors all 18 touched product, test, and QA files; `message-to-reality-checker.md` (`L20`) carries the pre-production non-destructive attestation.

## 2. Core Sparkle, Residency, SSRF & Authorization Audit

- **Pre-Truncation Secret Scrubbing (`agent/sparkle/pipeline.py:456-481`, `agent/sparkle/retrieval.py:248-253`):** `outbound_secret_scrubber` runs on full unsliced `req.prefix`/`req.suffix` before `1,500`/`500`-char slicing (short-circuit `status="secret_scrubbed"`, zero embedder/DB/LLM calls) and on `raw_chunk` before `[:_MAX_SNIPPET_CHARS]`, preserving `read_only=True` under `app_rls_reader` and the `18ms` timeout.
- **Two-Transaction Budget Split & Fail-Closed Settlement (`pipeline.py:230-310`, `528-550`, `746-760`):** `_to_budget_rls_context` preserves `credential_boundary`, `ephemeral_project_id`, `agent_principal_id`, `user_access_hash`, `token_scopes`, `aal_level`, deny-all frozensets; `contextlib.suppress` around `bind_rls_context` removed; `reservation_finalized = True` before `settle()` so settlement errors never refund.
- **Residency Lock, Per-Workspace `air_gap_mode`, Metadata Denylist:** `agent/providers/router.py:213-221` locks to `first_candidate.residency_tier`; `agent/sparkle/router.py:454-524, 610-615` reads `workspace_settings.air_gap_mode` under RLS and fails closed to `True`; `kanban/ai_config/net_guard.py` and `service.py` reuse `HARD_DENIED_METADATA_NETWORKS` / `is_hard_denied_metadata_ip`, strip trailing dots, and preserve `KAN-922` pool wiring.
- **Rate Limits & Surface-Matched Capabilities (`agent/sparkle/router.py:64-147, 276-290, 380-451, 590`):** per-principal (`30/60s`) and proxy-aware per-IP (`60/60s`) fail-closed limits (`429`/`503`) before body reads; `VIEW` (`404` when unreadable) then `COMMENT` (bit `2`, `surface == "comment"`) or `EDIT` (bit `4`) with `403` for `VIEW`-only callers before any budget use.

## 3. Coverage, Build Gates & Line Bounds

- `docs/qa/KAN-970/unit-test-results.txt`: `42 passed` + `59 passed` (`0` warnings under `-W error`) + offline `validate-sparkle` exit `0`; `pipeline.py` `98%`, `retrieval.py` `98%`, `router.py` `97%`, `net_guard.py` `96%`, `service.py` `95%`.
- `docs/qa/KAN-970/build-check.txt`: full-workspace `ruff`, `ruff format --check`, `mypy`, `lint-imports` (`2 kept, 0 broken`), `check_no_dashes --all` all exit `0`.
- All 17 `file:Lstart-Lend` ranges in `docs/qa/KAN-970/message-to-reality-checker.md` (`372 <= 420` Turn-1 lines) are within actual line bounds.
