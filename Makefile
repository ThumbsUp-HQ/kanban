.PHONY: check check-parallel fmt testdb-up testdb-down license image-slim image-standalone image-check-no-secrets hadolint compose-check db-new-migration db-check-migrations install-hooks

check:
	uv run ruff check .
	uv run ruff format --check .
	uv run mypy
	uv run lint-imports
	uv run python -m scripts.check_no_dashes --all
	uv run python -m scripts.check_docs_taxonomy
	uv run python -m database.migrations.cli check-migrations --static-only

check-parallel:
	uv run python -m scripts.ci.local_parallel_gate

install-hooks:
	uv run python -m scripts.ci.local_parallel_gate --install-hook

fmt:
	uv run ruff format .
	uv run ruff check --fix .

license:
	uv run python -m scripts.license_gate

db-new-migration:
	uv run kanban-ctl db new-migration $(REV) -m "$(MSG)"

db-check-migrations:
	uv run kanban-ctl db check-migrations --static-only

testdb-up:
	./scripts/testdb_up.sh

testdb-down:
	./scripts/testdb_down.sh

image-slim:
	docker build --target runtime-slim -t kanban:runtime-slim .
	$(MAKE) image-check-no-secrets IMAGE=kanban:runtime-slim

image-standalone:
	docker build -t kanban:latest .
	$(MAKE) image-check-no-secrets IMAGE=kanban:latest

image-check-no-secrets:
	@test -n "$(IMAGE)" || { echo "IMAGE is required"; exit 2; }
	docker run --rm --entrypoint /bin/sh "$(IMAGE)" -c 'test ! -e /opt/kanban/deploy/secrets && ! find /opt/kanban/deploy -name "*.txt" -print -quit | grep -q .'

hadolint:
	docker run --rm -i hadolint/hadolint@sha256:32dac94127fd60b7b7e3fbfc65e1383b9b5e25c9bfd7b8536de7a539fe68a12d < Dockerfile

compose-check:
	@created_dir=0; created_pg=0; created_pg_app=0; created_pg_mig=0; created_pg_relay=0; created_pg_agrt=0; created_vk_srv=0; created_app=0; created_mig=0; created_relay=0; created_agrt=0; created_agent=0; created_valkey=0; created_kek=0; created_pepper=0; created_hmac=0; created_gw=0; \
	if [ ! -d deploy/secrets ]; then install -d -m 0700 deploy/secrets; created_dir=1; fi; \
	if [ ! -f deploy/secrets/postgres_password.txt ]; then echo "placeholder_postgres_password" > deploy/secrets/postgres_password.txt; chmod 0600 deploy/secrets/postgres_password.txt; created_pg=1; fi; \
	if [ ! -f deploy/secrets/postgres_kanban_app_password.txt ]; then echo "placeholder_kanban_app_password" > deploy/secrets/postgres_kanban_app_password.txt; chmod 0600 deploy/secrets/postgres_kanban_app_password.txt; created_pg_app=1; fi; \
	if [ ! -f deploy/secrets/postgres_kanban_migrator_password.txt ]; then echo "placeholder_kanban_migrator_password" > deploy/secrets/postgres_kanban_migrator_password.txt; chmod 0600 deploy/secrets/postgres_kanban_migrator_password.txt; created_pg_mig=1; fi; \
	if [ ! -f deploy/secrets/postgres_kanban_relay_password.txt ]; then echo "placeholder_kanban_relay_password" > deploy/secrets/postgres_kanban_relay_password.txt; chmod 0600 deploy/secrets/postgres_kanban_relay_password.txt; created_pg_relay=1; fi; \
	if [ ! -f deploy/secrets/postgres_kanban_agent_runtime_password.txt ]; then echo "placeholder_kanban_agent_runtime_password" > deploy/secrets/postgres_kanban_agent_runtime_password.txt; chmod 0600 deploy/secrets/postgres_kanban_agent_runtime_password.txt; created_pg_agrt=1; fi; \
	if [ ! -f deploy/secrets/valkey_server_acl.txt ]; then echo "user default on >placeholder_valkey_acl_password ~* &* +@all" > deploy/secrets/valkey_server_acl.txt; chmod 0600 deploy/secrets/valkey_server_acl.txt; created_vk_srv=1; fi; \
	if [ ! -f deploy/secrets/kanban_app_password.txt ]; then echo "placeholder_kanban_app_password" > deploy/secrets/kanban_app_password.txt; chmod 0600 deploy/secrets/kanban_app_password.txt; created_app=1; fi; \
	if [ ! -f deploy/secrets/kanban_migrator_password.txt ]; then echo "placeholder_kanban_migrator_password" > deploy/secrets/kanban_migrator_password.txt; chmod 0600 deploy/secrets/kanban_migrator_password.txt; created_mig=1; fi; \
	if [ ! -f deploy/secrets/kanban_relay_password.txt ]; then echo "placeholder_kanban_relay_password" > deploy/secrets/kanban_relay_password.txt; chmod 0600 deploy/secrets/kanban_relay_password.txt; created_relay=1; fi; \
	if [ ! -f deploy/secrets/kanban_agent_runtime_password.txt ]; then echo "placeholder_kanban_agent_runtime_password" > deploy/secrets/kanban_agent_runtime_password.txt; chmod 0600 deploy/secrets/kanban_agent_runtime_password.txt; created_agrt=1; fi; \
	if [ ! -f deploy/secrets/agent_runtime_key.txt ]; then echo "placeholder_agent_runtime_key_32b" > deploy/secrets/agent_runtime_key.txt; chmod 0600 deploy/secrets/agent_runtime_key.txt; created_agent=1; fi; \
	if [ ! -f deploy/secrets/valkey_acl.txt ]; then echo "user default on >placeholder_valkey_acl_password ~* &* +@all" > deploy/secrets/valkey_acl.txt; chmod 0600 deploy/secrets/valkey_acl.txt; created_valkey=1; fi; \
	if [ ! -f deploy/secrets/master_kek.txt ]; then echo "placeholder_master_kek_32_bytes_long" > deploy/secrets/master_kek.txt; chmod 0600 deploy/secrets/master_kek.txt; created_kek=1; fi; \
	if [ ! -f deploy/secrets/auth_pepper.txt ]; then echo "placeholder_auth_pepper_32_bytes_long" > deploy/secrets/auth_pepper.txt; chmod 0600 deploy/secrets/auth_pepper.txt; created_pepper=1; fi; \
	if [ ! -f deploy/secrets/session_hmac_key.txt ]; then echo "placeholder_session_hmac_key_32_bytes" > deploy/secrets/session_hmac_key.txt; chmod 0600 deploy/secrets/session_hmac_key.txt; created_hmac=1; fi; \
	if [ ! -f deploy/secrets/mcp_gateway_key.txt ]; then echo "placeholder_mcp_gateway_key_32_bytes" > deploy/secrets/mcp_gateway_key.txt; chmod 0600 deploy/secrets/mcp_gateway_key.txt; created_gw=1; fi; \
	cleanup() { \
		[ "$$created_pg" -eq 1 ] && rm -f deploy/secrets/postgres_password.txt || true; \
		[ "$$created_pg_app" -eq 1 ] && rm -f deploy/secrets/postgres_kanban_app_password.txt || true; \
		[ "$$created_pg_mig" -eq 1 ] && rm -f deploy/secrets/postgres_kanban_migrator_password.txt || true; \
		[ "$$created_pg_relay" -eq 1 ] && rm -f deploy/secrets/postgres_kanban_relay_password.txt || true; \
		[ "$$created_pg_agrt" -eq 1 ] && rm -f deploy/secrets/postgres_kanban_agent_runtime_password.txt || true; \
		[ "$$created_vk_srv" -eq 1 ] && rm -f deploy/secrets/valkey_server_acl.txt || true; \
		[ "$$created_app" -eq 1 ] && rm -f deploy/secrets/kanban_app_password.txt || true; \
		[ "$$created_mig" -eq 1 ] && rm -f deploy/secrets/kanban_migrator_password.txt || true; \
		[ "$$created_relay" -eq 1 ] && rm -f deploy/secrets/kanban_relay_password.txt || true; \
		[ "$$created_agrt" -eq 1 ] && rm -f deploy/secrets/kanban_agent_runtime_password.txt || true; \
		[ "$$created_agent" -eq 1 ] && rm -f deploy/secrets/agent_runtime_key.txt || true; \
		[ "$$created_valkey" -eq 1 ] && rm -f deploy/secrets/valkey_acl.txt || true; \
		[ "$$created_kek" -eq 1 ] && rm -f deploy/secrets/master_kek.txt || true; \
		[ "$$created_pepper" -eq 1 ] && rm -f deploy/secrets/auth_pepper.txt || true; \
		[ "$$created_hmac" -eq 1 ] && rm -f deploy/secrets/session_hmac_key.txt || true; \
		[ "$$created_gw" -eq 1 ] && rm -f deploy/secrets/mcp_gateway_key.txt || true; \
		[ "$$created_dir" -eq 1 ] && rmdir deploy/secrets 2>/dev/null || true; \
	}; \
	trap cleanup EXIT; \
	docker compose -f docker-compose.yml --profile sandbox config --quiet; \
	uv run python -m scripts.check_compose_networks --check-exporters
