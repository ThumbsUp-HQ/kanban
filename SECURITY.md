# Security Policy

## Supported Versions

Security updates and patches are provided for the following release channels:

| Release Channel | Support Status | Notes |
| :--- | :--- | :--- |
| `latest stable SemVer tag` | Supported | Active security patches and container image updates (`vX.Y.Z` / `X.Y.Z`) |
| Pre-release tags (`-rc.N`) | Best-effort | Tested release candidates prior to promotion |
| Older releases and untagged snapshots | Unsupported | Upgrade to the latest stable SemVer tag |

## Reporting a Vulnerability

**Do not open public GitHub issues, pull requests, or public discussions for undisclosed security vulnerabilities.**

Report suspected security vulnerabilities privately to the security team:

- **GitHub Private Vulnerability Reporting:** [Submit a private security advisory](https://github.com/ThumbsUp-HQ/kanban/security/advisories/new)
- **Email:** `security@hackedyour.info`
- **Acknowledgment SLA:** Initial triage and acknowledgment within 24 hours
- **PGP Encryption:** PGP key fingerprint available upon request

When submitting a report, please include:

1. Affected release version (`KB_VERSION` or Git commit SHA) and deployment topology (`standalone` or multi-container `runtime-slim`).
2. Step-by-step reproduction instructions, proof-of-concept payload, or failing regression test.
3. Assessment of security impact and affected trust boundary.

We follow coordinated vulnerability disclosure (CVD): we acknowledge receipt within 24 hours, validate and develop a fix privately, publish a release with advisory notes, and credit reporters who wish to be acknowledged.

## Security Architecture and Scope Summary

The `thumbs-up-kanban` platform enforces a zero-trust, fail-closed design across all runtime boundaries:

- **Database Row-Level Security (`FORCE RLS`):** Two-tier PostgreSQL roles (`kanban_migrator` for DDL only, `kanban_app` with `NOBYPASSRLS`) and `FORCE ROW LEVEL SECURITY` on all tenant tables, failing closed to zero rows when session context is unbound.
- **Multi-Card Auth and Step-Up Access (`AAL2`):** WebAuthn/Passkeys, LDAP over TLS, TOTP, and verified OIDC claims (zero implicit account auto-merging), with `AAL2` step-up enforcement on administrative endpoints.
- **Three-Surface MCP Gateway:** Isolated `/mcp/agent`, `/mcp/docs`, and `/mcp/admin` endpoints enforcing `CredentialBoundary` scoping and two-stage confirmation for privileged actions.
- **Isolated Execution Sandboxes:** `TierAWasmRunner` (Wasmtime) and `TierBNsjailRunner` (`nsjail` Linux user/PID/mount/network namespaces with read-only workspace mounts and secret whiteout masks).

## Automated Security Monitoring and CI Boundary

The public GitHub repository (`ThumbsUp-HQ/kanban`) is configured strictly for automated security telemetry and alerts, while all build, test, and release CI/CD executes exclusively on self-hosted Forgejo (`.forgejo/workflows/`):

- **Enabled GitHub Security Controls:** Dependency Graph, Dependabot vulnerability alerts, Dependabot automated security updates (`.github/dependabot.yml`), CodeQL Default Setup (`extended` query suite for Python and JavaScript/TypeScript), Secret Scanning with Push Protection, Private Vulnerability Reporting, and Immutable Releases.
- **GitHub Actions Lockdown:** GitHub Actions is enabled solely to power GitHub-managed security scans (`allowed_actions: selected`, `github_owned_allowed: true`, `verified_allowed: false`, `sha_pinning_required: true`, read-only default `GITHUB_TOKEN`, external fork PR approval required for all outside collaborators, and zero GitHub Actions secrets, environments, or self-hosted runners).
- **Zero Custom GitHub Workflows:** `.github/workflows/` and `.github/actions/` are prohibited and enforced by automated contract tests (`kanban/tests/ci/test_github_workflows.py`). Live GitHub repository settings can be audited or re-applied via `scripts/ci/verify_github_security_policy.sh`.

## Full Threat Model and Architecture Reference

For the complete trust-boundary diagrams, STRIDE threat matrix, cryptographic key-derivation specifications, and local security audit commands, see [docs/SECURITY.md](./docs/SECURITY.md).
