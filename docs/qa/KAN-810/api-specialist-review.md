# KAN-810 API Specialist Review Status

- **Ticket:** `KAN-810` (`SEC-AGENT-001` - Multi-Vector Air-Gap and CIDR Egress Bypasses)
- **Modified Backend / Runtime Contracts:**
  - `agent/providers/ollama.py`: Removed automatic literal-IP CIDR augmentation in `OllamaSettings.validate_settings`, restricted `populate_default_cidrs_and_num_ctx` auto-population to `is_local_or_private_ip(ip)`, and enforced `is_hard_denied(ip)` rejection in `validate_settings`.
  - `agent/providers/router.py`: Derived candidate provider kind strictly from concrete runtime class identity (`GeminiProvider`, `OpenAIProvider`, `OllamaProvider`, exact `FixtureLLMProvider`), `.kind`, and class name precedence (never `residency_tier`, defaulting to `"unknown"`), and enforced async `enforce_local_private_egress` against `LOCAL_AND_PRIVATE_CIDRS` across all 5 router dispatch paths under air-gap mode (`air_gap_mode is not False`).
  - `kanban/ai_config/net_guard.py`: Hardened `is_private_lan_hostname` and `is_local_base_url` syntactically against integer/hex/octal IP tricks, IPv6 colons, empty/oversized labels, userinfo smuggling, and non-HTTP schemes, documented syntactic-only limits, and added async `enforce_local_private_egress` resolving and pinning targets strictly against `LOCAL_AND_PRIVATE_CIDRS`.
  - `kanban/api/v1/sticky_promo_ai.py`: Added async `_resolve_air_gap_mode` failing closed across env (`KB_AIR_GAP_MODE`, `KANBAN_AIR_GAP_MODE`), `app.state.settings`, `app.state.air_gap_mode`, and `WorkspaceSettings.air_gap_mode`, and re-scoped shared `ProviderRouter` / custom mock routers before dispatch.
- **Native Subagent Gate Status:**
  - Worker agents (`b-*`) do not hold coordinator `invoke_subagent` tool permissions for `.agents/agents/backend-architect.md` or `.agents/agents/api-tester.md`. Coordinator must execute or finalize the verbatim native API specialist subagent sign-off before ticket closure.
