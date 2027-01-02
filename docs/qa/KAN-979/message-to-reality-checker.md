# Message to Reality Checker - KAN-979 (Round 2)

## Summary
Remediated all KAN-979 Reality Checker #c2 bounce findings on branch `fix/kan979-r2` from HEAD (`3d2dfb6f0`). Only `docs/ENGINEERING_AND_RELEASE_PROCESS.md`, `scripts/tests/test_check_compose_networks.py`, and `docs/qa/KAN-979/` proof artifacts were modified on this branch. `main` was not pushed and `complete_work` was not called.

## Round 2 Fixes by Bounce Finding
1. **Eliminated live secret-in-argv leak (`docs/ENGINEERING_AND_RELEASE_PROCESS.md:217-225`):**
   - Replaced `--target-db-url "postgresql://postgres:${POSTGRES_PASSWORD}@postgres:5432/kanban"` with `--target-db-url-file /run/secrets/target_db_url`.
   - Added explicit guidance matching `docs/PROMOTION_AND_BACKUP.md:102`: store `postgresql://postgres@postgres:5432/kanban?sslmode=verify-full` with credentials supplied via `PGPASSFILE` or a mode `0600` secret file referenced by `--target-db-url-file`; never embed `${POSTGRES_PASSWORD}` in CLI argv.
   - Grepped all non-QA docs (`docs/`, `deploy/`, `README.md`) for `POSTGRES_PASSWORD}`: only the two explicit "never embed `${POSTGRES_PASSWORD}` in CLI argv" warning notes remain (`docs/PROMOTION_AND_BACKUP.md:102` and `docs/ENGINEERING_AND_RELEASE_PROCESS.md:225`).
2. **Enumerated 16 Compose secrets + automated count verification test:**
   - Confirmed `deploy/README.md` enumerates all 16 Compose secrets (`### Managed Secrets List (16 Total)`) matching `deploy/compose/docker-compose.yml:354-387` (UID `999:999` items 1-6; UID `65532:65532` items 7-16; `script-sandbox` UID `10001:10001` mounts zero secrets).
   - Added `test_deploy_readme_enumerates_all_compose_secrets` to `scripts/tests/test_check_compose_networks.py` parsing both `deploy/compose/docker-compose.yml` (`secrets:`) and `deploy/README.md`, asserting exact count `16` and exact set equality.
3. **`docs/SECURITY.md` parity & Nginx/OpenResty/NPM snippet:**
   - Verified `A1..A6` and `E1..E8` parity between `docs/SECURITY.md` and `/home/adamoutler/kanban/thumbs-up-kanban.wiki/Security-Architecture-and-Threat-Model.md` (external wiki repo checked read-only; not present inside this worktree).
   - Confirmed `docs/SECURITY.md:176-205` contains the exact Nginx/OpenResty/NPM snippet stripping `X-Client-Cert-Pem`, `X-Client-Cert-Der-B64`, `X-Client-Cert-CN`, `X-SSL-Client-Cert`, `X-KB-Service-Principal`, `X-KB-Internal-Auth`, `X-KB-Internal-Timestamp`, and `X-KB-Internal-Signature`, and overwriting `Host`, `X-Forwarded-For`, `X-Forwarded-Proto`, and `X-Forwarded-Host` with `proxy_http_version 1.1` and `client_max_body_size 32m`.
   - `docs/SECURITY.md` documents `16 Docker Compose secret` mounts and OAuth 2.1 (with OAuth 2.0 + S256 PKCE compatibility).
4. **Runtime-limit reconciliation:**
   - Verified both sites in `docs/AGENT_RUNTIME_REFERENCE.md` (lines 294-295 and line 388) match `agent/harnesses/in_app_sdk.py`: `MAX_TURNS_LIMIT = 12`, `MAX_TOOL_CALLS_LIMIT = 80`, `MAX_IMAGES_PER_RUN = 16`, `MAX_IMAGES_PER_TURN = 4`, `MAX_TOTAL_IMAGE_BYTES = 16 * 1024 * 1024` (16 MiB), and `MAX_TURN_TOOL_OUTPUT_BYTES = 262_144`.
   - Zero conflicting doc references to `MAX_IMAGES_PER_RUN` remain outside `docs/qa/`.

## Verification Results
- `docs/qa/KAN-979/unit-test-results.txt`:
  - `KB_TEST_SKIP_PG_CHECK=1 uv run pytest kanban/tests/security/test_security_model_contract.py scripts/tests/test_sync_dockerhub_readme.py kanban/tests/ci/test_github_workflows.py scripts/tests/test_check_compose_networks.py -W error`
  - Result: `59 passed in 3.87s`, `EXIT=0`.
- `docs/qa/KAN-979/build-check.txt`:
  - `uv run python -m scripts.check_docs_taxonomy` -> `EXIT=0` (0 violations).
  - `uv run python -m scripts.check_no_dashes --all` -> `EXIT=0`.
  - `python3 scripts/ci/sync_dockerhub_readme.py --dry-run` -> `19899/24000 UTF-8 bytes`, `EXIT=0`.
  - `grep -rn --exclude-dir=qa 'POSTGRES_PASSWORD}' docs/ deploy/ README.md` -> warning notes only (`EXIT=0`).
- `docs/qa/KAN-979/changed-files-manifest.txt`: computed last and verified via `sha256sum -c`.

## Zero Destructive Probes Attestation
Zero requests, deployments, or mutations were executed against `k.hackedyour.info`, `192.168.1.101`, or `inferrence1`. All validation ran locally and hermetically.
