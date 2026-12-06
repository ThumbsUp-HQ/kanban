.PHONY: check check-parallel fmt testdb-up testdb-down license image-slim image-standalone hadolint compose-check db-new-migration db-check-migrations install-hooks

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

image-standalone:
	docker build -t kanban:latest .

hadolint:
	docker run --rm -i hadolint/hadolint@sha256:32dac94127fd60b7b7e3fbfc65e1383b9b5e25c9bfd7b8536de7a539fe68a12d < Dockerfile

compose-check:
	install -d -m 0700 deploy/secrets
	test -f deploy/secrets/postgres_password.txt || echo "placeholder_postgres_password" > deploy/secrets/postgres_password.txt
	test -f deploy/secrets/master_kek.txt || echo "placeholder_master_kek_32_bytes_long" > deploy/secrets/master_kek.txt
	chmod 0600 deploy/secrets/*.txt
	docker compose -f docker-compose.yml --profile sandbox config --quiet
	uv run python -m scripts.check_compose_networks
