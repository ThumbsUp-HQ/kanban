# KAN-580 Verification Proof Packet (`[KB-GATE-TRANSCRIPT-LOGS]`)

## Summary
Implemented full, secret-scrubbed gate transaction transcript persistence (`workflow_gate_transcripts`, migration `p6_27_workflow_gate_transcripts`), incremental `TranscriptCollector` across `InAppSdkHarness`, `CliPipeHarness` (with partial stdout/stderr drain on timeout), `RemoteRunnerHarness` (`RunnerWssHub` with `422 INVALID_UTF8_SURROGATE`), and `TransitionEngine` (`sync_validator`, `sync_mutator`, `commit_signature`, `ci_check_run`, `slsa_provenance` + `SYNC_HOOK_APPROVED`/`SYNC_HOOK_REJECTED`), REST endpoints (`GET /api/v1/issues/{issue_ref}/gate-executions/{execution_id}/transcript` and `GET /api/v1/transitions/{execution_id}/transcript` with `timing_floor(25.0)` and `Cache-Control: private, no-store`), activity hydration + comment footer links, and `GateTranscriptModal` synced to `?gateTranscript=<execution_id>`.

## Verification Artifacts
- `unit-test-results.txt`: Pytest (`test_p6_27_workflow_gate_transcripts_migration.py`, `test_p1_17_models.py`, `test_p1_14_rls_catalog.py`, `test_transcript_collector.py`, `test_gate_transcripts.py`, `test_feature_comparison_parity.py`) + Vitest (`14` files, `220 passed` including `tokens.test.ts` and `cssTokensAudit.test.ts`).
- `build-or-typecheck.txt`: `kanban-ctl db check-migrations --static-only` (89 migrations, single head `p6_27_workflow_gate_transcripts`), `lint-imports`, `ruff check`, `mypy`, `eslint --max-warnings 0`, `npm --prefix kanban/web run build`, `check_no_dashes.py --all`.
- `contract-sample.json`: Live HTTP response from `GET /api/v1/issues/{issue_key}/gate-executions/{execution_id}/transcript`.
- `screenshots/`:
  - `01-gates-tab-desktop-light.png` (`1440x900` Light, `Gates` tab with `GATE_APPROVED` and `GATE_TIMED_OUT` + `View transcript ->` links)
  - `02-transcript-modal-desktop-light.png` (`1440x900` Light, `GateTranscriptModal` with expanded scrubbed tool call)
  - `03-transcript-modal-desktop-dark.png` (`1440x900` Dark, `GateTranscriptModal`)
  - `04-transcript-modal-mobile.png` (`390x844` Mobile, `GateTranscriptModal`)
  - `05-transcript-not-found-deeplink.png` (`1440x900` Light, `?gateTranscript=00000000-0000-0000-0000-000000000000` 404 state)
