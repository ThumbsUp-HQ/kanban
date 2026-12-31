# Backend & API Specialist Review - KAN-980 (`[SEC-AGENTS-001]`)

- **Ticket:** `KAN-980` (`[SEC-AGENTS-001]` Harden `llms.txt` Skill Verification, Onboarding Secrets/Shell Safety, and Skill Sandboxes)
- **Reviewer:** backend-architect (Native Custom Subagent)
- **Verdict: APPROVED**
- **Branch Commit Audited:** `0b66642693cbb2704a016615370381adc1f65794` (`feat/KAN-980` pre-merge head; target-file SHA-256 digests anchored in `docs/qa/KAN-980/changed-files-manifest.txt`)

## 1. Upstream Ed25519 Trust Anchor & Symlink-Safe Skill Installation / Dial-Down

- **Anti-TOFU Signature & Manifest Verification:** `kanban/ops/llms_txt.py:1011-1016`, `1620-1622`, `1916`, and `2239` (mirrored in root `llms.txt:8` and `26`) require verifying `X-Kanban-Skill-Signature` / `sha256` against a pinned upstream release Ed25519 key or Cosign-verified `SHA256SUMS.txt` (`cosign.pub`) before writing `.agents/skills/` or creating symlinks, and forbid trusting `public_key_ed25519` returned in the same HTTP response.
- **Symlink Refusal & Repository-Root Containment:** `kanban/ops/llms_txt.py:1018-1027` and `1628-1636` enforce `[ ! -L AGENTS.md ] && [ ! -L .agents ] && [ ! -L .claude ]`, `realpath -m` repository-root prefix checks, and regular-file guards on `CLAUDE.md` and `.claude/skills` before `ln -sf` / `ln -sfn`. Dial-down instructions (`kanban/ops/llms_txt.py:864-867`, `1586-1589`, `1746`, `llms.txt:29`) and `_assert_contained_non_symlink` (`agent/tests/test_onboarding_casting_behavior.py:56-86`, `305-338`) refuse symlinked or out-of-repo targets before deleting `.agents/skills/kanban-*`.

## 2. Admin Secret Isolation, Shell/Python Argument Safety, Hardened Container Boot & Byte Budgets

- **Zero Secrets in Agent Context:** `kanban/ops/llms_txt.py:990-997`, `1059-1063`, `1915-1917`, and `llms.txt:25-27` eliminate `kanban-ctl auth bootstrap --json-out -`; credentials are written under `umask 077` to an operator-only `0600` `/run/kanban/bootstrap.json` (or human TTY).
- **Explicit User Confirmation for Local Ollama Wiring:** `kanban/ops/llms_txt.py:999-1001`, `1061`, `1915`, and `llms.txt:25` require explicit confirmation (noting `host.docker.internal:11434` SSRF policy) before configuring `base_url` or models.
- **Zero Shell / `python3 -c` Interpolation:** Stage 2 (`kanban/ops/llms_txt.py:993-995`) passes `KB_PROJECT_NAME`, `KB_PROJECT_KEY` (`^[A-Z][A-Z0-9]{1,9}$`), and `KB_PRESET` via `docker exec -e`; Stage 4 (`kanban/ops/llms_txt.py:1041-1053`) uses `os.environ["KB_PROJECT_KEY"]` with `re.fullmatch` and `urllib.parse.urlencode`.
- **Digest-Pinned Image & Hardening:** `kanban/ops/llms_txt.py:950-964` and root `llms-setup.txt:10-26` replace `adamoutler/thumbs-up-kanban:latest` with `ghcr.io/thumbsup-hq/thumbs-up-kanban@sha256:<RELEASE_DIGEST>` (`cosign verify --key cosign.pub`) plus `--security-opt no-new-privileges:true`, `--cap-drop=ALL`, `--pids-limit 512`, `--memory 2g`, loopback binding, and `--tmpfs /run/kanban:rw,noexec,nosuid,nodev,size=16m`.
- **Byte Budgets & Root Parity:** `kanban/tests/docs/test_llms_and_skills.py:215-259` verifies root `llms.txt` / `llms-setup.txt` equality with `get_llms_txt_content()` / `get_llms_setup_txt_content()` and strict ceilings (`2048`, `2048`, `2400`, `12288`) across all 4 levels and worst-case cast query strings.

## 3. Project Skill Hardening & Sacred `Reality Checker` Byte-Parity

- `.agents/skills/kanban-admin/SKILL.md` (`L96-L103`, `L150-L154`): `STOR-02` corrected to `STOR-03` (`L98`); per-mutation user approval, strict host allowlist, and no HTTPS-to-HTTP downgrade before editing `ai_provider_configs.base_url`.
- `.agents/skills/kanban-agent-manager/SKILL.md` (`L64-L66`): `codex exec -s read-only -` for the Codex `reality-checker` mapping row.
- **Sacred `Reality Checker` Immutability:** zero edits; `kanban/tests/docs/test_llms_and_skills.py:118-135` verifies SHA-256 parity on `.agents/agents/reality-checker.md` (`49211fa7ae65a94a4afd97639e010a26d26d0ee21d40cbac746e60a40c33ce92`), `.agents/skills/kanban-agent-manager/references/reality-checker.md` (same digest), and `kanban/agents/reality_checker_persona.py` (`372137e9669ba713aa66854b37d38fdb3993c9f1adc07e45cb60e15b7c19f82f`).

## 4. Test Coverage, Build Gates & QA Packet Integrity

- `docs/qa/KAN-980/unit-test-results.txt` (L1-L12): `14 passed in 1.23s`, `0` warnings, `99%` branch coverage on `kanban/ops/llms_txt.py`, `EXIT_CODE=0`; `kanban/tests/api/test_llms_txt.py:858-863` updated for Stage 1 parity.
- `docs/qa/KAN-980/build-check.txt` (L1-L28): full-workspace `ruff`, `ruff format --check` (`4952` files), `mypy` (`1949` files), `lint-imports` (`2 kept, 0 broken`), `check_no_dashes --all`, `EXIT_CODE=0`.
- `docs/qa/KAN-980/message-to-reality-checker.md`: `357 <= 360` Turn-1 lines, every `Lstart-Lend` within actual line counts; `changed-files-manifest.txt` anchors all 13 target, test, and QA artifacts.
