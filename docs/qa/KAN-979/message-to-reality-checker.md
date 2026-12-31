# Message to Reality Checker - KAN-979

## Summary
Implemented KAN-979 (`[SEC-SECDOCS-003] Fix Unpinned Docs/Compose Refs, Nginx Header Stripping, 16-Secret Topology, and Runbook Leaks`) on branch `feat/KAN-979` from `main` (`41e358bba`). Only the 8 scoped documentation/Compose files and `docs/qa/KAN-979/` proof artifacts were modified. `scripts/tests/test_sync_dockerhub_readme.py` (owned by KAN-976) was NOT edited.

## Changes by Requirement
1. **`README.md`, `deploy/dockerhub/README.md`, `deploy/standalone/compose.yaml`:**
   - Replaced unpinned `raw.githubusercontent.com/.../main/llms-setup.txt` and `.git#main` refs with `v0.1.0` tag refs.
   - Removed instructions directing agents to read `/run/kanban/setup_token` from agent prompts (retained human-only note in `deploy/dockerhub/README.md` to satisfy unmodified `test_sync_dockerhub_readme.py:60`).
   - Replaced runnable mutable `adamoutler/thumbs-up-kanban:latest` image refs with digest-pinned `ghcr.io/thumbsup-hq/thumbs-up-kanban:v0.1.0@sha256:<RELEASE_DIGEST>`, added Cosign `verify-blob` verification step, container hardening flags (`no-new-privileges:true`, `pids_limit`, `mem_limit`), and `KB_BLOCK_CLEARTEXT_HTTP` guidance.
   - Replaced `curl -H "Authorization: Bearer ..."` over HTTP in `README.md` with stdin `-K -` over HTTPS.
   - `deploy/dockerhub/README.md` validated at `19899/24000` UTF-8 bytes with all `/llms.txt` tokens intact and zero `curl`.
2. **`deploy/README.md`, `docs/SECURITY.md`:**
   - Documented all 16 Compose secrets (`deploy/compose/docker-compose.yml:354-387`), 3-way UID split (`999:999`, `65532:65532`, `10001:10001`), port `8444:8444` mTLS runner ingress, `kanban-api` on `app_net+data_net+sandbox_net`, `kanban-migrate`, `outbox-relay`, `script-sandbox` (`--profile sandbox`), and `mcp-server` isolated from `data_net`.
   - Added Nginx/OpenResty/NPM `proxy_set_header` stripping for `X-Client-Cert-*`, `X-KB-Service-Principal`, `X-KB-Internal-*` and overwriting `Host`, `X-Forwarded-For`, `X-Forwarded-Proto`, `X-Forwarded-Host` plus `proxy_http_version 1.1` and `client_max_body_size 32m`.
   - Preserved `https://github.com/ThumbsUp-HQ/kanban/security/advisories/new`, `A1..A6`, `E1..E8`, and reconciled OAuth 2.1 (with OAuth 2.0 + S256 PKCE compatibility).
3. **`docs/CUTOVER.md`, `docs/PROMOTION_AND_BACKUP.md`, `docs/AGENT_RUNTIME_REFERENCE.md`:**
   - `docs/CUTOVER.md`: replaced unencrypted `pg_dump` with encrypted `kanban-ctl backup create/verify` (`--key-env KB_BACKUP_KEY`), fixed DB name `kanban_app` -> `kanban`, fixed `/tmp/kb-pgsock` -> `/var/run/postgresql`, moved `/tmp/user-map.yaml` and `/tmp/dry-run-report.json` into `${SNAPSHOT_DIR}` under `/var/lib/kanban/data/imports/...` (`STOR-05`), replaced `chmod 0600` race with `umask 077`, prompted silently for `SOURCE_API_KEY` + `unset`, and added `sslmode=verify-full` for TCP URLs.
   - `docs/PROMOTION_AND_BACKUP.md`: prompted silently for `KB_BACKUP_KEY`, added `--key-env KB_BACKUP_KEY`, replaced `--target-db-url` password-in-argv with `--target-db-url-file`, ran restore via `docker compose run --rm` on `data_net` with `attachments_data` named volume, added `--profile sandbox`, and preserved `STOR-01..08`, `URI-01..04`, `CRYP-01..04`.
   - `docs/AGENT_RUNTIME_REFERENCE.md`: documented passwordless `--database-url` / `DATABASE_URL` / `PGPASSFILE` guidance, and reconciled `InAppSdkHarness` limits with `agent/harnesses/in_app_sdk.py` (`MAX_TURNS_LIMIT=12`, `MAX_TOOL_CALLS_LIMIT=80`, `MAX_IMAGES_PER_RUN=16`, `MAX_IMAGES_PER_TURN=4`, `MAX_TOTAL_IMAGE_BYTES=16 MiB`, `MAX_TURN_TOOL_OUTPUT_BYTES=262_144`).

## Turn-1 Primary Source Files
- `README.md` (lines 29-36, 49-135, 161-165, 308-330)
- `deploy/dockerhub/README.md` (lines 48-70, 84-175, 215-225)
- `deploy/standalone/compose.yaml` (lines 1-35)
- `deploy/README.md` (lines 1-110)
- `docs/SECURITY.md` (lines 45-52, 144-150, 170-210, 395-406)
- `docs/CUTOVER.md` (lines 23-125, 185-205)
- `docs/PROMOTION_AND_BACKUP.md` (lines 36-112)
- `docs/AGENT_RUNTIME_REFERENCE.md` (lines 225-235, 290-300, 384-392)

## Verification Results
- `unit-test-results.txt`: `KB_TEST_SKIP_PG_CHECK=1 uv run pytest ... -W error` -> `58 passed in 3.22s`, `EXIT=0`.
- `build-check.txt`: `check_docs_taxonomy`, `check_no_dashes --all`, `sync_dockerhub_readme.py --dry-run` (`19899/24000` bytes) -> `EXIT=0`.
- `ui-specialist-review.md`: `N/A - Non-UI Ticket`.
- `API_SPECIALIST_GATE`: Pending external review per brief.

## Zero Destructive Probes Attestation
Zero requests, deployments, or mutations were executed against `k.hackedyour.info`, `192.168.1.101`, or `inferrence1`. All validation ran locally and hermetically.
