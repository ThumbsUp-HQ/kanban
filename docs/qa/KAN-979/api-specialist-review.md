Verdict: APPROVED
Branch Commit Audited: 2c34a9f0c (feat/KAN-979 pre-merge head; target-file SHA-256 digests anchored in docs/qa/KAN-979/changed-files-manifest.txt)

Read-only security review of all 8 target files and docs/qa/KAN-979/ passed:

1. README.md, deploy/dockerhub/README.md, deploy/standalone/compose.yaml:
   - Zero unpinned raw.githubusercontent.com/.../main/llms-setup.txt or .git#main refs (pinned to v0.1.0).
   - Agent prompts explicitly forbid reading /run/kanban/setup_token or handling setup URLs; human-only operator claim note preserved.
   - Runnable images use digest-pinned ghcr.io/thumbsup-hq/thumbs-up-kanban:v0.1.0@sha256:<RELEASE_DIGEST> with Cosign verify-blob, no-new-privileges:true, pids_limit: 256, mem_limit: 1g, and read-only/nosuid/noexec/nodev /run/kanban tmpfs.
   - Bearer token curl examples use HTTPS with stdin `-K -` (printf builtin, zero argv secret exposure); deploy/dockerhub/README.md has zero curl.
   - KB_BLOCK_CLEARTEXT_HTTP=true guidance documented; deploy/dockerhub/README.md at 19899/24000 UTF-8 bytes.

2. deploy/README.md, docs/SECURITY.md:
   - All 16 Compose secrets enumerated across the 3-way UID split (999:999 PG/Valkey, 65532:65532 app services, 10001:10001 zero-secret script-sandbox).
   - Port 8444:8444 mTLS runner ingress, kanban-api on app_net+data_net+sandbox_net, and mcp-server isolated from data_net accurately documented.
   - Nginx/OpenResty/NPM snippet strips X-Client-Cert-*, X-SSL-Client-Cert, X-KB-Service-Principal, and X-KB-Internal-*, overwrites Host and X-Forwarded-For/Proto/Host, blocks /api/v1/internal/ and /internal/ with 404, and sets server_tokens off / client_max_body_size 32m.
   - A1..A6 and E1..E8 matrices intact.

3. docs/CUTOVER.md, docs/PROMOTION_AND_BACKUP.md, docs/AGENT_RUNTIME_REFERENCE.md:
   - Unencrypted pg_dump replaced by kanban-ctl backup create/verify (KBBAK1 AES-256-GCM) with --key-env KB_BACKUP_KEY.
   - DB name is kanban; /tmp/kb-pgsock, /tmp/user-map.yaml, and /tmp/dry-run-report.json eliminated in favor of /var/run/postgresql and ${SNAPSHOT_DIR} under /var/lib/kanban/data/imports/... (STOR-05).
   - umask 077, silent read -rsp prompts, zero ${POSTGRES_PASSWORD} or --database-url argv secret leaks (--target-db-url-file used for restore), sslmode=verify-full on TCP URLs, --profile sandbox, and STOR-01..08 / URI-01..04 / CRYP-01..04 parity verified.
   - InAppSdkHarness limits reconciled (MAX_TURNS_LIMIT=12, MAX_TOOL_CALLS_LIMIT=80, MAX_IMAGES_PER_RUN=16, MAX_IMAGES_PER_TURN=4, MAX_TOTAL_IMAGE_BYTES=16 MiB, MAX_TURN_TOOL_OUTPUT_BYTES=262_144).

4. docs/qa/KAN-979/:
   - unit-test-results.txt: 58 passed in 3.22s, EXIT=0.
   - build-check.txt: check_docs_taxonomy, check_no_dashes --all, sync_dockerhub_readme.py --dry-run (19899/24000 bytes), EXIT=0.
   - primary-source-excerpts.md and message-to-reality-checker.md (zero destructive probes against k.hackedyour.info, 192.168.1.101, or inferrence1) are complete.
   - Zero em/en dashes.

Informational note (non-blocking): Option 3 local source build `docker run` commands in README.md:143-147 and deploy/dockerhub/README.md:196-209 omit `--security-opt no-new-privileges:true --pids-limit 256 --memory 1g`.

## Round-3 Count Reconciliation Note
The original audit above recorded `58 passed in 3.22s` prior to Round 2 adding `test_deploy_readme_enumerates_all_compose_secrets` to `scripts/tests/test_check_compose_networks.py`. In Round 3, re-running `KB_TEST_SKIP_PG_CHECK=1 uv run pytest kanban/tests/security/test_security_model_contract.py scripts/tests/test_sync_dockerhub_readme.py kanban/tests/ci/test_github_workflows.py scripts/tests/test_check_compose_networks.py -W error` produced `59 passed in 5.22s` (`EXIT=0`), matching `docs/qa/KAN-979/unit-test-results.txt`. Verdict (`APPROVED`) and original reviewer findings are unchanged.

## Round-3 Security Re-Audit (451cc40d9)

Verdict: **APPROVED**

- `--database-url` removed from `docs/AGENT_RUNTIME_REFERENCE.md:216-232`, replaced with env-based `DATABASE_URL` invocation matching `validate_sparkle.py`, `59 passed` reconciled, all checks EXIT 0.
