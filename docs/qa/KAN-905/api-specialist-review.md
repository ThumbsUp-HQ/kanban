# API & Security Specialist Review (Round 2): KAN-905

- **Ticket:** `KAN-905` (`[KB-AUDIT-SEC-API-01]`)
- **Reviewer Role:** Security Engineer (Application Security & API Specialist)
- **Worktree:** `/home/adamoutler/.gemini/antigravity-cli/worktrees/8767cbda-b2ab-45a7-9298-b4ebce8f3242/swarm-b-sec-api-a6238feb`
- **Commit Reviewed:** `cc3d05df85f8f9ae7a2b886ede6e08dfd15cbb48` (base `1f4a241c`)
- **Prior Verdict:** `CHANGES_REQUESTED` (Round 1 at `e3138a66`: `M-1`, `M-2`, `M-3`, plus `L-1`-`L-3`)
- **Verdict:** **`APPROVED`**

## Round 2 Confirmation Matrix

| Item | Status | Exact File:Line Evidence |
| :--- | :--- | :--- |
| `M-1`: `deploy/caddy/Caddyfile` edge parity & `/.well-known/*` safety | RESOLVED | `deploy/caddy/Caddyfile:49-83` places `handle /.well-known/oauth-*` (`L49`), `handle /.well-known/openid-configuration*` (`L55`), `handle /.well-known/security.txt` (`L61`), `handle /robots.txt` (`L67`), `handle /openapi.json` (`L73`), and `handle /.env` (`L79`) strictly **ahead of** `@dot_or_encoded_traversal path_regexp (?i)(/\.|%2e|%2f|%5c|%00)` (`L120-L123`), so none of the `/.well-known/*` endpoints are accidentally blocked. All 3 new routes proxy to `kanban-api:8000` with `import strip_internal_headers`. `@mcp` (`L111-L118`) and `:8444` (`L166`) emit `X-Robots-Tag "noindex, nofollow"`. Verified by `tests/deploy/test_sec_infra_001.py:1572-1614` (`test_kan905_caddyfile_edge_parity`) and `tests/deploy/test_sec_infra_004.py:89,231` (public `reverse_proxy` count `13`, total `14`, all stripping internal headers). |
| `L-3`: `kanban/web_static.py` nested traversal rejection | RESOLVED | `kanban/web_static.py:91-117` checks `_FORBIDDEN_ENCODED_TRAVERSAL` (`%2e`, `%2f`, `%5c`, `%00`) before and on every iteration of `for _ in range(4): nxt = urllib.parse.unquote(cur)` across both `unquoted_path` and `raw_path`, rejecting single-, double-, and triple-encoded (`%25252e`) traversals. Verified by `test_web_static_rejects_double_and_triple_encoded_traversal_directly` (`kanban/tests/security/test_audit_sec_api_hardening.py:1219-1226`). Previously missed lines `101-102,106` are now covered (only `102->98` remains). |
| `L-1` & `L-2`: `kanban/auth/sessions/cookies.py` strict peer & opt-in handling | RESOLVED | `kanban/auth/sessions/cookies.py:297-307` returns `False` for unrecognized non-empty `KB_ALLOW_INSECURE_HTTP_COOKIES` / `KANBAN_ALLOW_INSECURE_HTTP_COOKIES` values. `L315-L331` (`_is_loopback_or_testclient_peer`) requires an explicit `scope["client"]` carrying a loopback IP or `"testclient"` (fails closed when absent, empty, or invalid). `L334-L352` fails closed when neither Host nor URL host is present. File-level coverage rose to `99%` (`327 stmts, 4 miss, 152 br, 3 brpart`). |
| `M-2`: Coverage disclosure & `mcp_keys.py` new-line coverage | RESOLVED | `docs/qa/KAN-905/unit-test-results.txt` expands `--include` to all 15 modified production files (`TOTAL 5467 1779 2000 289 63%` for the 12-suite Round 2 subset). `test_mcp_keys_candidate_workspace_discovery_and_aal_cache_fallback` (`kanban/tests/security/test_audit_sec_api_hardening.py:1230-1292`) closes previously missed lines `1580-1581,1597-1601,1620` (only defensive partials `1594->1593` and `1600->1602` remain). `docs/qa/KAN-905/message-to-reality-checker.md:25-27` transparently discloses both the Round 1 24-suite baseline (`257 passed`, file-level `99%`/`99%`/`97%`/`95%`/`95%`/`86%`/`79%`/`64%`/`53%`) and Round 2 targeted suite coverage. |
| `M-3`: `test_feature_comparison_parity.py` & Turn-1 ranges | RESOLVED | `unit-test-results.txt` runs `test_feature_comparison_parity.py -k 'not test_feature_comparison_markdown_parity'`: **9/9 executed parity checks pass** (including `test_codebase_metrics_parity` OpenAPI `332`/`439`/`469` counts, `test_privacy_pledge_callout_present`, and `test_no_unicode_dashes`), totaling **`235 passed, 1 deselected in 60.99s`**, `-W error`, `EXIT=0`. Deselection of `test_feature_comparison_markdown_parity` is transparently documented in `message-to-reality-checker.md:28` (live sibling `b-docs` edit in `/home/adamoutler/kanban/thumbs-up-kanban.wiki/Feature-Comparison.md`, outside `KAN-905`). Turn-1 `<95`-line ranges now include `kanban/security/headers.py#L490-L525`, `kanban/api/internal/mcp_introspect.py#L249-L283`, and `deploy/caddy/Caddyfile#L62-L122, L145-L185`. |
| `build-check.txt` | PASS | All 6 echoed commands exited `0`: `ruff check kanban tests`, `ruff format --check kanban tests` (`1010 files`), `mypy kanban agent tests/deploy/test_sec_infra_001.py tests/deploy/test_sec_infra_004.py` (`1162 source files`), `lint-imports` (`2 kept, 0 broken`), `python -m scripts.check_no_dashes --all`, and `python scripts/ci/secret_scan_gate.py --full-history` (`0 un-allowlisted secrets detected`). |
| `changed-files-manifest.txt` & scope | PASS | `changed-files-manifest.txt` lists 12 entries (6 Turn-1 files including `deploy/caddy/Caddyfile` + 6 `docs/qa/KAN-905/` files), matching `qa_packet_verifier.py` contract. |

## Minor Non-Blocking Notes (Informational)

1. **`I-1` (Caddy edge triple-encoding regex, `deploy/caddy/Caddyfile:120`):** `(?i)(/\.|%(?:25)*(?:2e|2f|5c|00))` can extend edge `404` to arbitrary encoding depths in future cleanup.
2. **`I-2` (Docker bridge HTTP note, `message-to-reality-checker.md:19`):** Plain-HTTP Docker bridge port-forwarding presents a `172.x.x.x` peer IP, requiring `KB_ALLOW_INSECURE_HTTP_COOKIES=1` when TLS is not enabled.
3. **`I-3` (Minor line citation):** `tests/deploy/test_sec_infra_004.py` public count assertion is on line `89` (cited as `L88` in `message-to-reality-checker.md:21`).
4. **`I-4` (`test_feature_comparison_markdown_parity`):** Verified once `b-docs` merges external wiki edit.

## Final Verdict

**`APPROVED`**
