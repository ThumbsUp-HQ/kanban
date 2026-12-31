# Primary Source Excerpts - KAN-979

## 1. 16 Compose Secrets & 3-Way UID Split (`deploy/compose/docker-compose.yml:354-387`)
- UID `999:999` (`postgres`, `valkey`): `postgres_password`, `postgres_kanban_app_password`, `postgres_kanban_migrator_password`, `postgres_kanban_relay_password`, `postgres_kanban_agent_runtime_password`, `valkey_server_acl`.
- UID `65532:65532` (app services): `kanban_app_password`, `kanban_migrator_password`, `kanban_relay_password`, `kanban_agent_runtime_password`, `agent_runtime_key`, `valkey_acl`, `master_kek`, `auth_pepper`, `session_hmac_key`, `mcp_gateway_key`.
- UID `10001:10001` (`script-sandbox`, `profiles: ["sandbox"]`): zero secrets mounted.

## 2. Network & Port Topology (`deploy/compose/docker-compose.yml`)
- `reverse-proxy`: `80:80`, `443:443`, `443:443/udp`, `8444:8444` (mTLS runner ingress); networks `edge_net`, `app_net` (`172.28.0.10`).
- `kanban-api`: networks `app_net`, `data_net`, `sandbox_net`; `KANBAN_SANDBOX_ADDR: "script-sandbox:8765"`.
- `kanban-migrate`, `outbox-relay`, `postgres`, `valkey`: network `data_net` (`internal: true`).
- `mcp-server`: network `app_net` only (zero route to `data_net`, zero `master_kek`).
- `agent-runtime`: networks `app_net`, `egress_llm_net`.
- `script-sandbox`: network `sandbox_net` (`internal: true`), profile `sandbox`.

## 3. Header Stripping Reference (`deploy/caddy/Caddyfile:8-17`)
Strips `X-Client-Cert-Pem`, `X-Client-Cert-Der-B64`, `X-Client-Cert-CN`, `X-SSL-Client-Cert`, `X-KB-Service-Principal`, `X-KB-Internal-Auth`, `X-KB-Internal-Timestamp`, `X-KB-Internal-Signature`.

## 4. `InAppSdkHarness` Limits (`agent/harnesses/in_app_sdk.py:107-127`)
- `MAX_TOOL_OUTPUT_BYTES = 65_536`
- `MAX_TURN_TOOL_OUTPUT_BYTES = 262_144`
- `MAX_TOTAL_TOOL_OUTPUT_BYTES = 262_144`
- `MAX_TURNS_LIMIT = 12`
- `MAX_TOOL_CALLS_LIMIT = 80`
- `MAX_IMAGES_PER_RUN = 16`
- `MAX_IMAGES_PER_TURN = 4`
- `MAX_TOTAL_IMAGE_BYTES = 16 * 1024 * 1024`

## 5. Preserved Contracts
- `scripts/tests/test_sync_dockerhub_readme.py` (unmodified, owned by KAN-976): `deploy/dockerhub/README.md` at `19899/24000` bytes, zero `curl`, `/llms.txt` tokens intact, human-only `setup_token` command retained while agent prompts forbid reading it; `README.md` retains `thumbs-up-kanban:latest` only inside the discouraged-mutable-tag warning.
- `kanban/tests/security/test_security_model_contract.py`: `A1..A6`, `E1..E8`, `github.com/ThumbsUp-HQ/kanban/security/advisories/new`, OAuth 2.1 (with OAuth 2.0 + S256 PKCE compatibility) intact.
- `docs/PROMOTION_AND_BACKUP.md`: `STOR-01..08`, `URI-01..04`, `CRYP-01..04` table preserved verbatim.
