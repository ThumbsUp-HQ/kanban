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

db-new-migration: export REV := $(value REV)
db-new-migration: export MSG := $(value MSG)
db-new-migration:
	@test -n "$$REV" || { echo "REV is required"; exit 2; }
	@test -n "$$MSG" || { echo "MSG is required"; exit 2; }
	uv run kanban-ctl db new-migration "--message=$$MSG" -- "$$REV"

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

image-check-no-secrets: export IMAGE := $(value IMAGE)
image-check-no-secrets:
	@test -n "$$IMAGE" || { echo "IMAGE is required"; exit 2; }
	docker run --rm --entrypoint /bin/sh -- "$$IMAGE" -c 'test ! -e /opt/kanban/deploy/secrets && ! find /opt/kanban/deploy -name "*.txt" -print -quit | grep -q .'

hadolint:
	docker run --rm -i hadolint/hadolint@sha256:32dac94127fd60b7b7e3fbfc65e1383b9b5e25c9bfd7b8536de7a539fe68a12d < Dockerfile
	docker run --rm -i hadolint/hadolint@sha256:32dac94127fd60b7b7e3fbfc65e1383b9b5e25c9bfd7b8536de7a539fe68a12d < deploy/ci/Dockerfile.ci-base

compose-check:
	@set -eu; \
	umask 077; \
	staging="$$(mktemp -d)"; \
	trap 'rm -rf "$$staging"' EXIT; \
	mkdir -p "$$staging/deploy/compose" "$$staging/deploy/secrets"; \
	cp docker-compose.yml "$$staging/docker-compose.yml"; \
	cp deploy/compose/docker-compose.yml "$$staging/deploy/compose/docker-compose.yml"; \
	printf '%s\n' "placeholder_postgres_password" > "$$staging/deploy/secrets/postgres_password.txt"; \
	printf '%s\n' "placeholder_kanban_app_password" > "$$staging/deploy/secrets/postgres_kanban_app_password.txt"; \
	printf '%s\n' "placeholder_kanban_migrator_password" > "$$staging/deploy/secrets/postgres_kanban_migrator_password.txt"; \
	printf '%s\n' "placeholder_kanban_relay_password" > "$$staging/deploy/secrets/postgres_kanban_relay_password.txt"; \
	printf '%s\n' "placeholder_kanban_agent_runtime_password" > "$$staging/deploy/secrets/postgres_kanban_agent_runtime_password.txt"; \
	printf '%s\n' "user default on >placeholder_valkey_acl_password ~* &* +@all" > "$$staging/deploy/secrets/valkey_server_acl.txt"; \
	printf '%s\n' "placeholder_kanban_app_password" > "$$staging/deploy/secrets/kanban_app_password.txt"; \
	printf '%s\n' "placeholder_kanban_migrator_password" > "$$staging/deploy/secrets/kanban_migrator_password.txt"; \
	printf '%s\n' "placeholder_kanban_relay_password" > "$$staging/deploy/secrets/kanban_relay_password.txt"; \
	printf '%s\n' "placeholder_kanban_agent_runtime_password" > "$$staging/deploy/secrets/kanban_agent_runtime_password.txt"; \
	printf '%s\n' "placeholder_agent_runtime_key_32b" > "$$staging/deploy/secrets/agent_runtime_key.txt"; \
	printf '%s\n' "user default on >placeholder_valkey_acl_password ~* &* +@all" > "$$staging/deploy/secrets/valkey_acl.txt"; \
	printf '%s\n' "placeholder_master_kek_32_bytes_long" > "$$staging/deploy/secrets/master_kek.txt"; \
	printf '%s\n' "placeholder_auth_pepper_32_bytes_long" > "$$staging/deploy/secrets/auth_pepper.txt"; \
	printf '%s\n' "placeholder_session_hmac_key_32_bytes" > "$$staging/deploy/secrets/session_hmac_key.txt"; \
	printf '%s\n' "placeholder_mcp_gateway_key_32_bytes" > "$$staging/deploy/secrets/mcp_gateway_key.txt"; \
	docker compose -f "$$staging/docker-compose.yml" --profile sandbox config --quiet; \
	docker compose -f "$$staging/deploy/compose/docker-compose.yml" --profile sandbox config --quiet; \
	uv run python -m scripts.check_compose_networks --check-exporters
