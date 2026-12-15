# KAN-835 API & Supply-Chain Contract Specialist Review

**Ticket:** KAN-835 (`[KB-TRUST-RELEASE-TAGS-03] Tag-Driven GitHub Releases Publisher, SemVer Multi-Target Docker Hub Tagging & Signed Checksum/SBOM Bundle`)
**Status:** APPROVED
**Reviewer Scope:** GitHub Releases REST API v3 client (`scripts/release/publish_github_release.py`), OpenAPI 3.1 deterministic export, CycloneDX 1.5 SBOM stamping, and SemVer tag planning API (`scripts/release/compute_release_tags.py`).

## 1. GitHub Releases API Client & Transport Security Audit

- **Zero External Dependencies:** `scripts/release/publish_github_release.py` uses Python 3.12 standard library modules exclusively (`urllib.request`, `urllib.error`, `urllib.parse`, `tarfile`, `gzip`, `hashlib`, `hmac`, `json`, `os`) for HTTP transport, archive creation, and cryptographic hashing.
- **Strict Host & TLS Allowlist (`validate_github_api_url`):**
  - Enforces `scheme == "https"`, `port is None`, `username is None`, `password is None`, and exact hostname membership in `{"api.github.com", "uploads.github.com"}`.
  - Rejects `http://`, non-GitHub hosts, lookalike suffixes (`api.github.com.evil.example`), embedded credentials, and control characters/whitespace before any socket is opened.
- **Credential Hygiene & Error Scrubbing (`scrub_secrets`):**
  - `GITHUB_RELEASE_TOKEN` is read exclusively from `os.environ` (no CLI `--token` argument exists in `build_parser()`).
  - Control characters in `GITHUB_RELEASE_TOKEN` are rejected prior to HTTP requests.
  - Both `urllib.error.HTTPError` and `urllib.error.URLError` pass through `scrub_secrets(...)` with `raise ... from None`, redacting exact token values and `Bearer`/`token` authorization strings to `[REDACTED]`.
- **Fail-Closed Idempotency (`_resolve_or_create_release`, `_verify_existing_release_checksums`):**
  - Existing non-draft releases fail closed with `ReleasePublishError` unless `--allow-idempotent-retry` is explicitly supplied AND the published `SHA256SUMS.txt` asset matches the staged `SHA256SUMS.txt` byte-for-byte via `hmac.compare_digest`.
  - Existing draft releases are cleanly reconciled via `PATCH`, conflicting draft assets are deleted, and all 4 assets are uploaded.

## 2. Release Artifact & OpenAPI 3.1 Contract Verification

- **CycloneDX 1.5 SBOM (`thumbs-up-kanban-<tag>-sbom.cdx.json`):** Generated via `kanban.ops.sbom.generate_cyclonedx_1_5` with `KB_VERSION` stamped to the normalized SemVer version (`0.3.0-rc.1`), deterministic UUIDv5 serial number, and canonical sorted-key JSON output.
- **OpenAPI 3.1 Snapshot (`thumbs-up-kanban-<tag>-openapi.json`):** Exported offline via `kanban.tools.export_openapi.export_openapi()` with `info.version` stamped to `KB_VERSION` and `info["x-openapi-bundle-hash"]` preserved (`056d38aeb276c2eb71af9affea4be6b48123e0de0db298ae648a74e90de2e42f` on `--dry-run` `v0.3.0-rc.1`).
- **Compose Bundle (`thumbs-up-kanban-<tag>-compose-bundle.tar.gz`):** Packages `deploy/compose/docker-compose.yml`, `deploy/compose/init-db-roles.sh`, `deploy/caddy/Caddyfile`, `deploy/seccomp/`, and `docs/PROMOTION_AND_BACKUP.md` with normalized headers (`mtime=0`, `uid=0`, `gid=0`, `uname="root"`, `gname="root"`), deterministic gzip header (`filename=""`, `mtime=0`), `0` symlink dereferencing, and `0` `deploy/secrets` files.
- **Checksums (`SHA256SUMS.txt`):** Verified via `sha256sum -c SHA256SUMS.txt` with all 3 attached artifacts reporting `OK`.

## 3. SemVer Tag Planner Contract (`scripts/release/compute_release_tags.py`)

- Validates tags strictly against `^v(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-rc\.([1-9]\d*))?\Z` (`re.ASCII`, max 64 chars, zero control chars).
- Aligns `version` normalization (`raw_tag[1:]`) with `KAN-833` (`kanban.ops.build_info.normalize_semver_tag`).
- Generates exact multi-target tag plans for all 4 Dockerfile stages (`standalone`, `runtime-slim`, `agent-runner`, `sandbox`) while preventing `:latest` and major tag downgrades on older-branch hotfixes (e.g., `v1.1.9` when `v1.2.0` exists).

## 4. Verdict

All API, security, schema, and static verification gates (`ruff`, `mypy --strict`, `lint-imports`, `actionlint`, 67/67 pytest tests at 97% coverage) passed with zero errors. **Status: APPROVED.**
