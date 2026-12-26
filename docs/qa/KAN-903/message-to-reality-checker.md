# Forensic QA Proof Packet - KAN-903

## Ticket Scope
`KAN-903` (Stage 4): Self-Hosting with Docker and Backups, SSO/LDAP/Passkeys/2FA, Roles and Guest Access, Workspace/Project/Admin Settings, System Health and Troubleshooting, and enriched Environment Variables/Docker Volumes/Ports Reference (`configuration-value-reference`).
- Worktree: `/home/adamoutler/.gemini/antigravity-cli/worktrees/faad8a44-d47f-4f44-b844-56ba426efd5c/swarm-engine-lead-2fdde4ff`
- Branch: `docs/user-first-overhaul`
- Commit: `8438e77d` (plus `build_configuration_reference` / `build_config_chapter` in `scripts/sync_wiki_bundle.py`, finalized in `9264b009`)

## Verification Summary
- Delivered all 5 prefix-free Stage 4 guides (`Self-Hosting-Docker-and-Backups.md`, `SSO-LDAP-Passkeys-and-2FA.md`, `Roles-Permissions-and-Guest-Access.md`, `Workspace-Project-and-Admin-Settings.md`, `System-Health-and-Troubleshooting.md`) and purged the 5 replaced legacy Stage 4 filenames.
- Integrated `build_configuration_reference()` and `build_config_chapter()` into `scripts/sync_wiki_bundle.py` with prefix-free `# Environment Variables, Docker Volumes, and Ports Reference`, 10-line `.env` template, `STOR-01`..`STOR-08` volume map, network ports table, and all `KAN-563` environment variables preserved.
- Verified `/run/kanban/setup_token` (log-redacted `[REDACTED:SETUP_TOKEN]`), `activity_records`/`activity_chain_heads`, all 16 `LinkKind` enum values, `68-admin-browser-qa.png` + `69-standard-user-negative-rbac.png` retention, and 100% of all 49 in-app `#anchor` targets.
- Approved by `@fact-anchor-verifier` (#41) and `@editorial-critic` (#52).
- Verified with `pytest` (132/132 passed), `make check` (0 violations), and full `pnpm --dir kanban/web test:unit` (348 files / 5,288 tests passed).
