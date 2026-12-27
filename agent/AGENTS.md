# Agent Runtime Module Manifest (`kanban-agent`)

## Responsibility
Multi-provider LLM and autonomous agent runtime supporting OpenAI, Ollama, and Gemini providers, as well as zero-shell CLI pipe harnesses (`agy -p`, `codex exec -s read-only -`) and outbound mTLS remote repository runners. Powers scripted workflow transition helpers, permission-filtered inline cursor completions (Sparkle FIM), sticky-to-doc synthesis, and semantic search.

For detailed `kanban-agent` CLI subcommand contracts, provider wire tables, Sparkle FIM pipeline internals, token budget enforcement, sticky-to-doc structuring, and transition harness specifications, see [`docs/AGENT_RUNTIME_REFERENCE.md`](../docs/AGENT_RUNTIME_REFERENCE.md).

## Depends On
- `mcp` (`kanban-mcp` package for invoking platform MCP tools and resources).

## Depended On By
Top-level platform orchestration and workflow triggers (highest layer in workspace hierarchy).

## Inbound Contracts
- Workflow transition events, inline completion requests, and autonomous agent task triggers.
- Pluggable deterministic AI Response Fixtures (`FixtureLLMProvider`, `FixtureCLIRunner`) for fast offline test isolation.
- **Protected Pre-Production Instance Boundary (`test kanban` / `inferrence1` / `192.168.1.101` / `k.hackedyour.info`):** Do not treat the live `👍kanban` instance at `k.hackedyour.info` / `192.168.1.101` / `inferrence1` ("test kanban") as a destructive test bed for agent runs or CLI validations. It is actively used by the user via human interfaces to validate progression and will become our production `👍kanban` instance. Only non-destructive validation (e.g., creating an isolated test workspace, project, ticket, list, view, cycle, module, doc, or sticky) or explicitly requested operator actions (e.g., catastrophic database problems, login troubleshooting, or live issue examples) are permitted against it.

## Outbound Contracts
- Structured prompts and tool calls dispatched to configured LLM backends and CLI harnesses.
- Model Context Protocol tool execution requests dispatched to `kanban-mcp` using on-behalf-of (OBO) user context.
- Cascading storage contracts (`STOR-03`, `STOR-08`): `agent-runtime` shares the persistent `git_mirrors_data` bare git mirror volume (`/var/lib/kanban/data/git-mirrors`, `KANBAN_REPO_MIRROR_DIR` / `KANBAN_GIT_MIRRORS_DIR`) with `kanban-api` so workflow gate runners inspect exact repository commits without path drift (`STOR-03`), and `agent-runner` (`HOME=/nonexistent`) persists enrolled mTLS client keypairs and `runner.toml` in `KB_RUNNER_STATE_DIR=/var/lib/kanban-runner` (`VOLUME /var/lib/kanban-runner`, mode `0700`, `STOR-08`).

## Performance Budgets
- Inline cursor Sparkle completion FIM latency: p95 < 150ms (18ms `app_rls_reader` DB `statement_timeout`, 115ms provider TTFT SLA, 130ms overall pipeline timeout).
- Offline fixture-based agent test execution < 10ms per scenario.
- CLI runner subprocess execution timeout default 30 seconds; sandboxed bare-Git read-only tools capped at 5.0s per command and 64 KiB output.

## Failure Modes
- Upstream provider rate limiting (HTTP 429) or 5xx faults triggering `ProviderRouter` circuit breaker (`CLOSED` -> `OPEN` -> `HALF_OPEN`) and exponential backoff retry within the locked `residency_tier`.
- Air-gap egress violation raising `EgressDenied(code="AIR_GAP_EGRESS_DENIED")` before socket allocation; SSRF / metadata IP resolution raising `OLLAMA_METADATA_DENIED` / `OLLAMA_CIDR_DENIED` or `REDIRECT_REFUSED`.
- Provider authentication failure or CLI runner subprocess timeout marking transition gate failed (fail-closed `kb-transition-verdict/v1` with `ctx.verdict_nonce`).
- Model output schema validation error, safety block, or tool-loop cap breach failing closed (`ExitCode.SCHEMA_OR_POLICY_VIOLATION = 2`).

## Architecture & CLI Summary
- **CLI Workbench (`kanban-agent`):** Typed zero-shell validation subcommands (`validate-transition`, `validate-sparkle`, `validate-sticky-promo`, `validate-qa-packet`, `validate-tool-call`, `validate-lemmas`, `benchmark-gatelab`) emitting the 4-section `ValidationReport` with deterministic exit codes (`0` OK, `1` `RUNTIME_ERROR`, `2` `SCHEMA_OR_POLICY_VIOLATION`). `validate-lemmas` (`agent/cli_commands/validate_lemmas.py`) executes the 32-lemma ROBDD proof engine, seeded DRT oracles, symlink-safe `0600` SMT-LIB2 export (`--emit-smt2`), and `kb-lemma-cassette/v1` multi-hop `AMEP I1..I6` delegation YAML cassettes 100% offline (`--disable-socket` safe). For the 15-scenario GATELAB calibration suite and Dual-Gate A/B metrics, see [`docs/GATELAB_EVALUATION.md`](../docs/GATELAB_EVALUATION.md).
- **Gate Runner Attenuation Witness & Transcript Proof Receipt (`agent/gates/runner.py`, `agent/gates/worker.py`):** Before launching any transition-gate harness execution, `attest_gate_dispatch_attenuation` verifies the 3-hop delegation chain (`workflow_execution` -> project `connection_scope` -> `kb_agt_eph_*` read-only `<= 4`-tool `VIEW` `ephemeral_token`) via `verify_attenuation_chain`, mints `LemmaWitness[AttenuatedDelegationProven]`, fails closed (`DELEGATION_ATTENUATION_VIOLATION` / `DELEGATION_CHAIN_REVOKED`) prior to harness invocation if ephemeral claims violate `AMEP I1..I6`, and attaches a scrubbed `kb-lemma-receipt/v1` `proof_receipt` (`THM_AGENT_DELEGATION_CONFINEMENT_AND_REVOCATION`, `0` raw token bytes, preserved across `TranscriptCollector` metadata truncation) onto `harness_metadata`.
- **Provider Adapters & Resilience:** `OllamaProvider`, `GeminiProvider` (`vertex` / `ai_studio_paid` only), `OpenAIProvider` (`store=False`), `ProviderRouter`, `CircuitBreaker`, `AirGapGuard`, and `BudgetEnforcer` (`ai_token_ledgers`).
- **Hardware-Aware Context Sizing (`KAN-619`):** `resolve_context_profile` probes active server slots, model native limits, capabilities, and Open WebUI `/ollama/api/*` or `llama.cpp` `/props` with a 300s TTL cache (`kanban/ai_config/model_capabilities.py`), rescues 4k Ollama floors to 32k, caps cold >128k Ollama models to 131,072 with automatic HTTP 500 OOM step-down `(131072 -> 65536 -> 32768 -> 16384)`, never emits `options.num_ctx` on vLLM/LM Studio/llama.cpp/LiteLLM/Cloud OpenAI/Gemini, and enforces task eligibility (`MODEL_INELIGIBLE_FOR_TASK`).
- **Transition Harnesses & Lazy Watermark Compression:** `InAppSdkHarness` (`agent/harnesses/in_app_sdk.py`), `cli_pipe` (`agy -p`, `codex exec -s read-only -`), and `remote_runner` (TLS 1.3 mTLS WSS), supporting `60m` (`3_600_000` ms) gate timeout ceilings with proportional `compute_final_verdict_reserve_ms` (`FINAL_VERDICT_RESERVE_MS = 90_000`, capped at `5m` via `MAX_FINAL_VERDICT_RESERVE_MS = 300_000`, `KAN-893`), scaling output ceilings via `compute_context_budgets` (`4096` at 16k, `8192` at 32k-64k, `16384` at >=96k), preserving turns verbatim below the `78%` `watermark_tokens` threshold (`agent/harnesses/context_compressor.py`) before compressing oldest tool turns and evicting prior images, non-throwing wire tool deserialization (`build_wire_tool_call`), and 3-stage verdict extraction + fail-closed sealing.
- **Tool Schemas & Onboarding Casting Tests:** `agent/tools/schemas.py` (`MCP_READ_TOOL_DEFINITIONS` carrying `search_tickets` Query DSL hints and `ConfigDict(extra="forbid", strict=True)` via `validate_tool_args`) and `agent/tests/test_onboarding_casting_behavior.py` (`KAN-895`) offline `FixtureLLMProvider` behavioral suite verifying `/llms.txt` 4-level onboarding casting.
- See [`docs/AGENT_RUNTIME_REFERENCE.md`](../docs/AGENT_RUNTIME_REFERENCE.md) for full wire tables, error codes, and subcommand flags.

## Formal Security Lemmas & Trusted Computing Base (TCB) Grounding Boundary

- **What Formal QF_BV Lemmas Prove:** The 32-lemma ROBDD catalog (`kanban/security/lemmas/`), seeded Differential Random Testing (DRT) oracles, PostgreSQL `pg_catalog` RLS equivalence checks, and runtime `LemmaWitness[L]` / `verify_attenuation_chain` guards mechanically prove finite-domain policy implications across bitmask RBAC explicit-deny precedence, quadruple OBO capability intersection, MCP surface/project scope narrowing, AMEP I1..I6 delegation attenuation and revocation liveness, lease fencing monotonicity, and catalog-to-oracle parity.
- **What Formal Lemmas Cannot Prove Alone (TCB Assumptions):** Symbolic QF_BV proofs verify the modeled policy state machine; they cannot by themselves prove the absence of unmodeled host, parser, or dataflow vulnerabilities in the surrounding Trusted Computing Base (such as SSRF/DNS rebinding in HTTP transports, filesystem symlink/path traversal, DOM/HTML/SVG XSS parser differentials, ReDoS in regex scrubbers, kernel/nsjail sandbox escapes, or cryptographic library side channels).
- **Mandatory Implementation Grounding:** Every Tier 0 `[sources]` assumption (`SRC_E1`..`SRC_E8`, `SRC_DB`) must remain independently grounded by concrete runtime enforcement and regression tests (pre-encode UTF-16 surrogate rejection, `nh3` + hidden-DOM sanitization, `AirGapGuard` / IP-literal SSRF checks, `O_NOFOLLOW` descriptor walks, `ScriptDepthGuard`, `nsjail` + Kafel seccomp policies, and `FORCE ROW LEVEL SECURITY` under `kanban_app`). Never treat a `PROVEN` lemma verdict or `kb-lemma-receipt/v1` receipt as a substitute for concrete input validation, transport hardening, or fuzz/integration testing.
