# API & Cryptographic Specialist Review: KAN-612 (`[KB-ED25519-SIGNED-LLMS-SKILLS]`)

- **Verdict:** `APPROVED`
- **Reviewer:** Backend Architect (API & Cryptographic Specialist)
- **Reviewed Commit:** `af083b51`
- **Scope:** Ed25519 cryptographic signing for `/llms-skills`, `/llms-skills/{slug}.md`, and `/api/v1/system/skills`; CRYP-01 HKDF contract & KAT vector; fail-closed production KEK resolution; OpenAPI schema parity; `/mcp/docs` tool list parity.

---

## 1. Files & Artifacts Audited

- `kanban/storage_contracts.py` (`MASTER_KEK_HKDF_PURPOSES` CRYP-01 contract)
- `kanban/ops/llms_txt.py` (Ed25519 signing/verification, canonical frame, KEK resolution, bounded signature cache, `/llms-skills` index route, signature headers, `/mcp/docs` tool list sync)
- `kanban/api/v1/system.py` (`GET /api/v1/system/skills` signing context wiring and `503 SIGNING_KEY_UNAVAILABLE` handling)
- `kanban/tests/api/test_llms_txt.py` (12 tests)
- `kanban/tests/contracts/test_storage_and_url_contracts.py` (11 tests, including frozen CRYP-01 KAT)
- `docs/qa/KAN-612/git-diff.patch` (948 lines)
- `docs/qa/KAN-612/unit-test-results.txt` (33 passed, 100% statement and branch coverage on `kanban/ops/llms_txt.py`)
- `docs/qa/KAN-612/build-check.txt` (`ruff check`, `ruff format --check`, `mypy`, `scripts.check_no_dashes` all exit 0)
- `docs/qa/KAN-612/skills-catalog-sample.json` (live response capture for `/api/v1/system/skills`, `/llms-skills`, and `/llms-skills/kanban-ticket.md`)

---

## 2. Verification Matrix

### 2.1 CRYP-01 HKDF Purpose & Frozen KAT - PASS
- `kanban/storage_contracts.py` registers `"llms-skills-ed25519-v1"` in `MASTER_KEK_HKDF_PURPOSES` (6 frozen purposes total) under `# CASCADING CONTRACT [CRYP-01]`.
- `kanban/ops/llms_txt.py` declares `SKILL_SIGNING_HKDF_PURPOSE: Final[str] = "llms-skills-ed25519-v1"` with the matching `# CASCADING CONTRACT [CRYP-01]` annotation and derives the 32-byte Ed25519 seed via `derive_subkey(root_kek, SKILL_SIGNING_HKDF_PURPOSE)`.
- `kanban/tests/contracts/test_storage_and_url_contracts.py` freezes the Known Answer Test vector `"kek_skills_ed25519": "0a72ce6c9703e2a8df39b6d44df0ffbe3d110ca8c15ba72010d6884efbbd6825"` and updates the `MASTER_KEK_HKDF_PURPOSES` cardinality assertion to `6`.
- Verified passing in `test_frozen_hkdf_and_aes_gcm_aad_kat_vectors` and `test_cascading_contract_annotations_and_docs_invariants`.

### 2.2 Fail-Closed Production KEK Resolution & Cache Hygiene - PASS
- `_resolve_signing_root_kek()` resolves key material in deterministic precedence order:
  1. `app.state.key_material` (or explicit `key_material` argument)
  2. Environment sources (`KANBAN_KEYRING_FILE`, `KB_KEYRING_PATH`, `KANBAN_MASTER_KEK`, `KB_MASTER_KEK_B64`) via `load_key_material()`
  3. Explicit `settings.keyring_path` or existing resolved keyring path via `load_key_material(keyring_path)`
  4. Fail-closed check `_is_production_fail_closed(settings)`: raises `KeyMaterialError` whenever production mode is active (default outside pytest, or explicit `deployment_mode="production"` / `KB_DEPLOYMENT_MODE=production` / `KANBAN_DEPLOYMENT_MODE=production` inside pytest).
  5. Ephemeral CSPRNG fallback (`_get_ephemeral_test_kek()` using `secrets.token_bytes(32)`, never a static seed) strictly for unconfigured non-production unit tests.
- All three endpoints (`GET /api/v1/system/skills`, `GET/HEAD /llms-skills`, `GET/HEAD /llms-skills/{slug}.md`) translate `KeyMaterialError` into RFC 9457 `ProblemException` with HTTP `503`, `code="SIGNING_KEY_UNAVAILABLE"`, `application/problem+json`, and non-leaky detail text.
- `_SKILL_SIGNATURE_CACHE` is an `OrderedDict[tuple[str, str], SkillSignature]` keyed strictly by `(key_id, slug)` and bounded at `_MAX_SIGNATURE_CACHE_ENTRIES = 64` with LRU eviction. `SkillSignature` stores only public metadata (`signing_alg`, `key_id`, `public_key_ed25519`, `signature_ed25519`); zero raw 32-byte private seeds or `Ed25519PrivateKey` instances are retained in module globals or cache entries.
- Verified in `test_production_missing_kek_fails_closed` and `test_kek_rotation_keyring_resolution_and_cache_hygiene`.

### 2.3 Canonical Signing Frame, OpenAPI Parity & Signature Headers - PASS
- `build_skill_signing_frame(slug, body)` constructs the length-prefixed, domain-separated canonical frame:
  `b"thumbs-up-kanban-skill-v1\x00" + len(slug_b).to_bytes(2, "big") + slug_b + len(body_b).to_bytes(4, "big") + body_b`
  This prevents cross-slug substitution, prefix/suffix extension, and framing ambiguity.
- `LlmsSkillDescriptor` adds scalar/Literal fields (`signing_alg: Literal["Ed25519"]`, `key_id: str`, `public_key_ed25519: str`, `signature_ed25519: str`) and `LlmsSkillsCatalogResponse` adds (`signing_alg: Literal["Ed25519"]`, `key_id: str`, `public_key_ed25519: str`).
- OpenAPI component schema count remains exactly `417` (0 new schemas added), verified by `test_openapi_schema_count_parity_preserved`.
- `GET`/`HEAD /llms-skills/{slug}.md` emits `X-Kanban-Skill-Signature` and `X-Kanban-Skill-Key-Id`, matching the JSON catalog and Markdown index (`skills-catalog-sample.json` confirms identical `key_id` `ed25519-c4399a7d76e63a43` and matching 64-byte base64url Ed25519 signature across all three surfaces).
- Verified with raw `cryptography.hazmat.primitives.asymmetric.ed25519.Ed25519PublicKey.verify()`, 1-byte tamper negative tests, cross-slug substitution negative tests, and malformed base64url negative tests in `test_llms_skills_index_and_ed25519_verification`.

### 2.4 `/llms-skills` Route Hardening, Caching & HTTP Semantics - PASS
- Mounted as `@router.api_route("/llms-skills", methods=["GET", "HEAD"], include_in_schema=False)` before `/llms-skills/{skill_slug:path}`.
- Served via `_serve_cached_text()` with:
  - `Content-Type: text/markdown; charset=utf-8`
  - Deterministic SHA-256 `ETag` (changes on KEK rotation because signatures and `key_id` are embedded in the index body)
  - `If-None-Match` -> `304 Not Modified` with empty body
  - `HEAD` -> `200 OK` with `Content-Length`, `ETag`, and `X-Kanban-Skill-Key-Id` and empty body
  - `Cache-Control: public, max-age=300, must-revalidate` and `X-Content-Type-Options: nosniff`
  - Host header CRLF/NUL injection check -> `400 application/problem+json`
  - `MAX_LLMS_TXT_BYTES` (12,288 bytes) size guard
- `POST /llms-skills` returns `405 Method Not Allowed` with `Allow` header containing `GET` and `HEAD`.
- `/llms-skills/{skill_slug:path}` enforces strict allowlist matching against `ALLOWED_SKILL_SLUGS` + `.md` suffix, rejecting traversal/unknown paths with `404 Not Found` `ProblemException`.

### 2.5 `/mcp/docs` Tool List Parity - PASS
- `kanban/ops/llms_txt.py` updates the `/llms.txt` Docs Surface line to:
  `- Docs Surface (/mcp/docs): 3 knowledge tools (search, create, update).`
- `test_llms_txt_docs_surface_tools_parity` imports `mcp.surfaces.docs.DOCS_TOOL_NAMES` directly and asserts exact parity plus absence of all four retired tool names (`search_docs`, `read_doc`, `manage_stickies`, `promote_sticky_to_doc`).

---

## 3. Quality Gate & Test Evidence Summary

- **Pytest (`docs/qa/KAN-612/unit-test-results.txt`):** `33 passed in 34.71s`
  - `kanban/tests/api/test_llms_txt.py`: 12 passed
  - `kanban/tests/contracts/test_storage_and_url_contracts.py`: 11 passed
  - `kanban/tests/test_feature_comparison_parity.py`: 10 passed
- **Coverage:** `kanban/ops/llms_txt.py` - 261 statements, 0 missed, 46 branches, 0 partial (**100%**).
- **Static Checks (`docs/qa/KAN-612/build-check.txt`):**
  - `uv run ruff check`: exit 0
  - `uv run ruff format --check`: exit 0 (5 files formatted)
  - `uv run mypy`: exit 0 (4 source files, 0 issues)
  - `uv run python -m scripts.check_no_dashes`: exit 0

---

## 4. Non-Blocking Advisory Note

- `_SKILL_SIGNATURE_CACHE` (`OrderedDict`) is accessed from both `async def` routes (`llms_skills_index_endpoint`, `llms_skill_endpoint`) on the event loop and sync `def get_system_skills_endpoint` in FastAPI's worker threadpool. With 4 static skill slugs and a 64-entry cap, eviction is not triggered in normal operation, so this is non-blocking; in a future hardening pass, guarding `_SKILL_SIGNATURE_CACHE` mutations with a `threading.Lock` (or making `get_system_skills_endpoint` `async def`) will guarantee strict thread-safety under concurrent KEK rotation.

---

## 5. Final Sign-Off

Commit `af083b51` satisfies all cryptographic, fail-closed, OpenAPI parity, HTTP hardening, and `/mcp/docs` parity requirements for KAN-612 with 100% statement and branch coverage on `kanban/ops/llms_txt.py` and zero static analysis findings.

**Status: `APPROVED`**
