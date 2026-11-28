# API Specialist Review - KAN-549

Verdict: APPROVED

Verified against commit 582a9046:
- clean_ollama_schema / clean_gemini_schema share one dereference + strip path (schema_utils.py); no $defs/$ref/title/default/nullable anyOf.
- agent/tools/schemas.py emits cleaned, dereferenced tool schemas with repo-relative path notes.
- OllamaProvider cleans tools and format schemas, adds "type": "function" to wire assistant tool_calls.
- HTTP 500 with parser markers raises non-retryable ProviderProtocolError(code="MALFORMED_PROVIDER_OUTPUT").
- Availability retry is bounded to 3 attempts, only for 502/503/504, ConnectError, RemoteProtocolError, within the overall deadline.
- test_ollama_schema_and_retry.py is committed in 582a9046 and present in git-diff.patch (refreshed).
- Tests: 67 passed locally (ollama suites); recorded run 241 passed, 96% coverage.
