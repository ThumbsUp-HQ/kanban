# Verification Proof Packet: KAN-612

## Ticket Summary
`KAN-612` (`[KB-ED25519-SIGNED-LLMS-SKILLS]`): Add deterministic Ed25519 skill signatures derived from `MASTER_KEK` via `CRYP-01` HKDF-SHA256, serve `GET` / `HEAD /llms-skills` Markdown index route, and synchronize `/mcp/docs` tool names in `/llms.txt`.

## Scope & Modified Files
1. `kanban/storage_contracts.py` - Registered frozen HKDF purpose `"llms-skills-ed25519-v1"` under `MASTER_KEK_HKDF_PURPOSES` (`# CASCADING CONTRACT [CRYP-01]:`).
2. `kanban/ops/llms_txt.py` - Implemented deterministic Ed25519 signing over length-prefixed domain-separated canonical frame (`b"thumbs-up-kanban-skill-v1\x00" + len(slug_b).to_bytes(2, "big") + slug_b + len(body_b).to_bytes(4, "big") + body_b`), fail-closed production KEK resolution (`KeyMaterialError` -> `503 ProblemDetails`), ephemeral process-local CSPRNG fallback for zero-env unit tests, bounded `(key_id, slug)` public signature cache with zero raw 32-byte private seed retention in module globals, scalar/`Literal["Ed25519"]` fields on `LlmsSkillDescriptor` and `LlmsSkillsCatalogResponse`, `X-Kanban-Skill-Signature` + `X-Kanban-Skill-Key-Id` headers on `GET`/`HEAD /llms-skills/{slug}.md`, `GET`/`HEAD /llms-skills` Markdown index route, and synced `/mcp/docs` tool names to `(search, create, update)` without modifying Section 1b.
3. `kanban/api/v1/system.py` - Wired `request.app.state.settings` and `request.app.state.key_material` into `get_llms_skills_catalog()` and mapped `KeyMaterialError` to `503 ProblemDetails` (`SIGNING_KEY_UNAVAILABLE`).
4. `kanban/tests/contracts/test_storage_and_url_contracts.py` - Updated `len(MASTER_KEK_HKDF_PURPOSES) == 6` and added frozen KAT digest `"kek_skills_ed25519": "0a72ce6c9703e2a8df39b6d44df0ffbe3d110ca8c15ba72010d6884efbbd6825"` to `_FROZEN_KAT_HEX`.
5. `kanban/tests/api/test_llms_txt.py` - Added comprehensive positive, negative, security, KEK-rotation, keyring-resolution, cache-eviction, `DOCS_TOOL_NAMES` parity, and OpenAPI schema-count parity tests achieving 100% statement and branch coverage on `kanban/ops/llms_txt.py`.

## Proof Artifacts in `docs/qa/KAN-612/`
- `git-diff.patch` - Raw unified diff of all 5 modified files.
- `unit-test-results.txt` - Raw pytest output: 33 passed, 0 failed, `kanban/ops/llms_txt.py` 100% coverage (261 stmts / 0 miss / 46 branches / 0 partial).
- `build-check.txt` - Raw output of `uv run ruff check`, `uv run ruff format --check`, `uv run mypy`, and `uv run python -m scripts.check_no_dashes` (all exit 0).
- `skills-catalog-sample.json` - Raw live ASGI output from `GET /api/v1/system/skills`, `GET /llms-skills`, and signature headers from `GET /llms-skills/kanban-ticket.md`.
- `changed-files-manifest.txt` - SHA-256 checksums for all modified files and proof artifacts, verified with `sha256sum -c`.

## OpenAPI Parity Note
Adding scalar and `Literal["Ed25519"]` fields directly onto `LlmsSkillDescriptor` and `LlmsSkillsCatalogResponse` introduced 0 new schemas, preserving exact parity with `kanban/tests/test_feature_comparison_parity.py` (309 paths / 414 ops / 417 schemas).
