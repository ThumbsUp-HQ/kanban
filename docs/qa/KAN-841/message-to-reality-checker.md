# KAN-841 Forensic QA Dossier: Hardened RFC 9116 `/.well-known/security.txt` Endpoint

## Overview
- **Ticket:** `KAN-841` (`[KB-TRUST-SECURITY-TXT-10] Implement Hardened RFC 9116 /.well-known/security.txt Endpoint with CRLF & Host-Poisoning Guards`)
- **Branch:** `feat/kan-841`
- **Dependencies:** `KAN-833` (root `SECURITY.md` disclosure policy target)
- **Visual Screenshots:** `N/A - Non-UI Plain-Text RFC 9116 Metadata Endpoint Ticket` (`api-specialist-review.md` and `ui-specialist-review.md` included)

## Turn-1 Primary Source Files

| Artifact / File | Role | Exact Line Ranges (in `git-diff.patch`) |
| :--- | :--- | :--- |
| `kanban/settings.py` | `security_contact` & `security_expires` fields, `AliasChoices`, CRLF/control/surrogate/scheme/UTC validators | `docs/qa/KAN-841/git-diff.patch:L198-L317` |
| `kanban/ops/security_txt.py` | RFC 9116 renderer (`render_security_txt`), defense-in-depth guards, `mount_security_txt_route` (`GET`/`HEAD`, `include_in_schema=False`) | `docs/qa/KAN-841/git-diff.patch:L34-L197` |
| `kanban/app.py` | Mounts `mount_security_txt_route(app)` before `PrecompressedSPAStaticApp` | `docs/qa/KAN-841/git-diff.patch:L18-L33` |
| `deploy/caddy/Caddyfile` | Explicit `handle /.well-known/security.txt` proxy to `kanban-api:8000` with `strip_internal_headers` | `docs/qa/KAN-841/git-diff.patch:L1-L17` |
| `kanban/tests/util/test_security_txt.py` | Positive, CRLF/scheme negative, Host-poisoning negative, RFC 3339 boundary, OpenAPI non-drift, SPA & Caddyfile tests | `docs/qa/KAN-841/git-diff.patch:L318-L656` |

## Definition of Done Traceability

| DoD Criterion | Verification Evidence & Source Mapping |
| :--- | :--- |
| **1. Validated `security_contact` & `security_expires` settings (`kanban/settings.py`)** | `git-diff.patch:L215-L314` adds `security_contact` (`AliasChoices("KB_SECURITY_CONTACT", "KANBAN_SECURITY_CONTACT", "security_contact")`, default `mailto:security@hackedyour.info`) and `security_expires` (`AliasChoices("KB_SECURITY_EXPIRES", "KANBAN_SECURITY_EXPIRES", "security_expires")`, default `2027-06-01T00:00:00Z`). `reject_control_or_surrogate_chars` rejects CR/LF/NUL/control chars `<0x20`/DEL/UTF-16 surrogates prior to space stripping; bare `user@domain` auto-prefixes `mailto:`; length `>256` and schemes outside `("mailto", "https")` raise `ValueError`; `security_expires` enforces strict `YYYY-MM-DDTHH:MM:SSZ` UTC calendar validation. |
| **2. Hardened RFC 9116 renderer & route (`kanban/ops/security_txt.py`, `kanban/app.py`, `deploy/caddy/Caddyfile`)** | `git-diff.patch:L34-L197` implements `render_security_txt(settings)` and `mount_security_txt_route(app)` (`GET`/`HEAD`, `include_in_schema=False`, `text/plain; charset=utf-8`, `Cache-Control: public, max-age=86400`), mounted in `kanban/app.py` (`git-diff.patch:L26-L30`) before `PrecompressedSPAStaticApp` and routed in `deploy/caddy/Caddyfile` (`git-diff.patch:L9-L13`). Emits `Contact`, `Expires`, `Preferred-Languages: en`, HTTPS-only `Canonical` (omitted on `http://localhost:8080`), and `Policy`. Inherits `SecurityHeadersMiddleware` `X-Content-Type-Options: nosniff` and `Content-Security-Policy: default-src 'none'; ...` (verified in `docs/qa/KAN-841/contract-sample.txt`). |
| **3. Unit tests passing with >=95% coverage & `-W error`** | `docs/qa/KAN-841/unit-test-results.txt`: `uv run pytest kanban/tests/util/test_security_txt.py scripts/tests/test_ci_workflow.py -W error --disable-socket --allow-unix-socket --cov=kanban.ops.security_txt --cov-report=term-missing -v` passed **70/70** tests with **100%** statement and branch coverage on `kanban/ops/security_txt.py` (`77 stmts, 0 miss, 18 branches, 0 brpart`). |
| **4. Build / Type / Lint / OpenAPI clean** | `docs/qa/KAN-841/build-check.txt`: `make check` (`ruff check`, `ruff format --check`, `mypy`, `lint-imports`, `check_no_dashes --all`, `check_docs_taxonomy`, `check-migrations --static-only`) and `pnpm --dir kanban/web check:api` all exited with code `0` and `0` errors. |
| **5. Passive Forensic Proof Packet complete** | `docs/qa/KAN-841/` contains `git-diff.patch`, `unit-test-results.txt`, `build-check.txt`, `contract-sample.txt`, `api-specialist-review.md`, `ui-specialist-review.md`, `message-to-reality-checker.md`, and `sha256sum`-verified `changed-files-manifest.txt`. |
