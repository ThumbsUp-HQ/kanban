## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `read_file` on Turn 1:

| File | Exact Line Range | Role |
| :--- | :--- | :--- |
| `kanban/importer/plane_mapper.py` | `L1-L240` | Primary Source (`_append_md_attachments`, `normalize_content_and_rewrite_attachments`) |
| `kanban/importer/plane_importer.py` | `L290-L335, L685-L745` | Primary Source (`Project.description_markdown`, `Module.description_markdown`) |
| `kanban/tests/ops/test_sec_opsio_013.py` | `L1-L650` | Security Regression, Parity & Boundary Tests |
| `kanban/tests/importer/test_plane_mapper.py` | `L1-L210` | Existing PlaneMapper Unit Tests |
| `kanban/tests/importer/test_plane_importer.py` | `L1-L672` | Existing PlaneImporter Tests |

---

# Verification Packet for KAN-675 (SEC-OPSIO-013)

- **Branch:** `fix/KAN-675-sec`
- **Finding:** `SEC-OPSIO-013` (`CWE-79`, MEDIUM) - Post-Sanitization HTML Injection via `.md` Attachment Filenames and Unsanitized Project/Module Descriptions in Plane Importer.

## Implemented Fix

1. **Sanitized `.md` Attachment Filename and Collapsible Block Re-Normalization in `kanban/importer/plane_mapper.py` (`L8, L156-L180, L228-L231`):**
   - Added `_append_md_attachments(raw_html_or_md, markdown, md_attachments)` called by `PlaneMapper.normalize_content_and_rewrite_attachments`.
   - Sanitizes every `md_fn` via `html.escape(normalize_plain_text(md_fn), quote=True)` prior to assembling `<details>\n<summary>Attachment: {safe_md_fn}</summary>\n\n{md_content}\n\n</details>`, neutralizing tag breakout (`</summary><script>...</script>`), event-handler injection (`<img src=x onerror=alert(1)>`), HTML-entity-encoded breakout payloads (`&lt;/summary&gt;`), hidden-DOM prompt injection, and UTF-16 lone surrogates (`ContentNormalizeError: INVALID_UTF8_SURROGATE`) fail-closed.
   - Re-runs `normalize_to_markdown(markdown, mode="auto")` after assembling the collapsible `<details>/<summary>` block so no post-sanitization HTML/script/event-handler or hidden-DOM payload in `.md` filenames or bodies can bypass the Rust `nh3` allowlist or hidden-DOM pruner.

2. **Project and Module Description Normalization and Secret Push Protection in `kanban/importer/plane_importer.py` (`L295-L301, L324, L690-L694, L733`):**
   - In `PlaneImporter._execute_import`, routed `p.description` (for `Project.description_markdown`) and `mod.description` (for `Module.description_markdown`) through `normalize_to_markdown(..., mode="auto")` and `enforce_secret_push_protection(..., field="description_markdown")` before object registration and database persistence.
   - Handled `None`, empty (`""`), and whitespace-only descriptions gracefully (`p.description or ""`, `mod.description or ""`) so legitimate Plane imports never regress while XSS, `javascript:` URIs, hidden prompt-injection DOM, UTF-16 surrogates, and secret tokens are sanitized or rejected fail-closed.

3. **Security Regression Suite (`kanban/tests/ops/test_sec_opsio_013.py`):**
   - **Category 1 (Happy-Path Positive):** Verified legitimate `.md` attachments, inline asset URL rewriting, idempotency, HTML/Markdown `Project.description_markdown` and `Module.description_markdown` normalization, and `None`/empty description handling.
   - **Category 2 (Exploit / Bypass Closure):** Parametrized tests across `</summary><script>alert(1)</script>`, `<img src=x onerror=alert(1)>`, `<details open ontoggle=alert(1)>`, entity-encoded `&lt;/summary&gt;`, quote attribute breakout, hidden-DOM prompt injection, collapsible body re-sanitization, UTF-16 lone surrogates (`0xD800`, `0xDFFF`), and `Project`/`Module` XSS, `javascript:`, hidden-DOM, surrogate, and secret token (`SECRET_DETECTED_IN_PAYLOAD`) blocking.
   - **Category 3 (Environment & Mode Compatibility Parity):** Verified `dry_run=True` secret blocking, merge mode (`target_project_identifier`) module/attachment sanitization parity, and HTML vs Markdown raw input parity.
   - **Category 4 (Resource, Concurrency & Boundary Limits):** Verified `SAVEPOINT`-isolated `kanban_app` role with `FORCE ROW LEVEL SECURITY` cross-tenant isolation, whitespace-only descriptions, 500-char filenames, and concurrent `ThreadPoolExecutor` mapper calls.

## Verification Summary

- **Combined Test Run (`docs/qa/KAN-675/unit-test-results.txt`):**
  - Command: `KB_TEST_DB_PREFIX=kanban_test_k675 uv run pytest kanban/tests/ops/test_sec_opsio_013.py kanban/tests/contracts/test_storage_and_url_contracts.py kanban/tests/importer/ kanban/tests/cli/test_import_plane_cli.py --cov=kanban.importer.plane_mapper --cov=kanban.importer.plane_importer --cov-report=term-missing -v -W error`
  - Result: `158 passed in 32.38s` (`-W error`, zero warnings)
  - Coverage: `kanban/importer/plane_importer.py` `96%` (`555` stmts, `14` miss, `192` branches, `17` partial); `kanban/importer/plane_mapper.py` `97%` (`154` stmts, `3` miss, `64` branches, `1` partial); `TOTAL` `96%`.
- **Static Gates (`docs/qa/KAN-675/build-check.txt`):**
  - `uv run ruff check .` -> `All checks passed!`
  - `uv run ruff format --check .` -> `4186 files already formatted`
  - `uv run mypy` -> `Success: no issues found in 1704 source files`
  - `uv run lint-imports` -> `Contracts: 2 kept, 0 broken.`
  - `uv run python -m scripts.check_no_dashes --all` -> exit `0`
