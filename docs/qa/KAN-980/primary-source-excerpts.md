# KAN-980 Primary Source Excerpts (Verbatim From Disk)

Generated programmatically via `Path.read_text(encoding='utf-8').splitlines()` (1-indexed) on `fix/kan980-drift` (base `348be2e544aee99a58ff67fe2ef41e95dd935326`).

## `kanban/ops/llms_txt.py` (`L950-L968`) - Stage 1 digest-pinned image and container hardening
```text
950: Set `KB_IMAGE` to a digest-pinned `ThumbsUp-HQ/kanban` release verified via `cosign verify --key cosign.pub` (never `:latest`):
951: ```bash
952: KB_IMAGE="ghcr.io/thumbsup-hq/thumbs-up-kanban@sha256:<RELEASE_DIGEST>"
953: docker run -d \\
954:   --name thumbs-up-kanban \\
955:   --restart unless-stopped \\
956:   --security-opt no-new-privileges:true \\
957:   --cap-drop=ALL \\
958:   --pids-limit 512 \\
959:   --memory 2g \\
960:   -p 127.0.0.1:8080:8080 \\
961:   -e KB_PUBLIC_ORIGIN=http://localhost:8080 \\
962:   -v kanban_data:/var/lib/kanban/data \\
963:   --tmpfs /run/kanban:rw,noexec,nosuid,nodev,size=16m \\
964:   "$KB_IMAGE"
965: ```
966: 
967: ## 3. Wait for HTTP 200 & Verify Storage
968: ```bash
```

## `kanban/ops/llms_txt.py` (`L989-L1006`) - Stage 2 umask 077 bootstrap.json, docker exec -e, Ollama confirmation
```text
989: - `KB_PROJECT_NAME`: printable repo name without control chars (fallback `General`).
990: - `KB_PROJECT_KEY`: strict `^[A-Z][A-Z0-9]{1,9}$` (fallback `GEN`).
991: - `KB_PRESET`: pass `--preset security` (seeds `cve-id`, `impact`, `likelihood`) for AppSec/pentest repos (`SECURITY.md` advisories, `semgrep`, `trivy`, `codeql`); else `--preset developer`.
992: 
993: ## 2. Run Non-Interactive CLI Bootstrap (Secrets Outside Agent Context)
994: Write credentials to an operator-only `0600` file (or human TTY prompt). NEVER print admin secrets to stdout or agent chat context:
995: ```bash
996: # Validate KB_PROJECT_KEY matches ^[A-Z][A-Z0-9]{1,9}$ and KB_PRESET is developer|security
997: docker exec -e KB_PROJECT_NAME -e KB_PROJECT_KEY -e KB_PRESET thumbs-up-kanban \\
998:   sh -eu -c 'umask 077; kanban-ctl auth bootstrap --project-name "$KB_PROJECT_NAME" --project-key "$KB_PROJECT_KEY" --preset "$KB_PRESET" --json-out /run/kanban/bootstrap.json'
999: ```
1000: Do NOT read `temp_password` or `bootstrap_api_key` into agent context. Instruct the human operator to read/rotate them directly from the `0600` file (or TTY).
1001: 
1002: ## 3. Optional Local Ollama (Explicit User Confirmation Required)
1003: Probe `http://localhost:11434/api/tags`. Before configuring `provider_kind: "ollama"`, `base_url: "http://host.docker.internal:11434"` (note SSRF policy / allowlist), or discovered models, obtain **explicit user confirmation** and let the human apply it via Admin UI or an operator-side script.
1004: 
1005: ## 4. Revoke Ephemeral Bootstrap Key & Advance
1006: ```bash
```

## `kanban/ops/llms_txt.py` (`L1012-L1034`) - Stage 3 anti-TOFU trust anchor and symlink containment
```text
1012: 
1013: Install strictly inside repo (`.agents/skills/`, `AGENTS.md`). Never touch `~/` dotfiles unless asked.
1014: 
1015: ## 1. Download & Verify Skills
1016: Verify `X-Kanban-Skill-Signature`/`sha256` against pinned upstream Ed25519 key or Cosign-verified `SHA256SUMS.txt` (`cosign.pub`) before writing files. Never trust same-response `public_key_ed25519` (TOFU):
1017: - `/llms-skills/kanban-ticket.md` -> `.agents/skills/kanban-ticket/SKILL.md`
1018: - `/llms-skills/kanban-agent-manager.md` -> `.agents/skills/kanban-agent-manager/SKILL.md`
1019: - `/llms-skills/reality-checker.md` (verbatim) -> `.agents/skills/kanban-agent-manager/references/reality-checker.md`
1020: 
1021: ## 2. Safe Cross-Harness Symlinks
1022: ```bash
1023: r=$(pwd -P); [ ! -L AGENTS.md ] && [ ! -L .agents ] && [ ! -L .claude ] || exit 1
1024: case "$(realpath -m AGENTS.md)" in "$r"/*) ;; *) exit 1;; esac
1025: case "$(realpath -m .claude)" in "$r"/*) ;; *) exit 1;; esac
1026: [ ! -e CLAUDE.md ] || [ -L CLAUDE.md ] || exit 1
1027: ln -sf AGENTS.md CLAUDE.md && mkdir -p .claude
1028: [ ! -e .claude/skills ] || [ -L .claude/skills ] || exit 1
1029: ln -sfn ../.agents/skills .claude/skills
1030: ```
1031: 
1032: ## 3. Add Trigger Block to `AGENTS.md`
1033: ```markdown
1034: <!-- BEGIN THUMBS-UP-KANBAN WORKFLOW -->
```

## `kanban/ops/llms_txt.py` (`L1047-L1070`) - Stage 4 env-passed KB_PROJECT_KEY, re.fullmatch, secret-free URLs
```text
1047: 
1048: ## 1. Open Two Secret-Free Browser Tabs
1049: Pass `KB_PROJECT_KEY` via environment (never interpolate `<KEY>` into `python3 -c`):
1050: ```bash
1051: KB_PROJECT_KEY="$KB_PROJECT_KEY" python3 - <<'PY'
1052: import os, re, urllib.parse, webbrowser
1053: key = os.environ["KB_PROJECT_KEY"]
1054: if not re.fullmatch(r"[A-Z][A-Z0-9]{1,9}", key):
1055:     raise SystemExit("Invalid project key")
1056: webbrowser.open("http://localhost:8080/settings/profile?onboarding=password#change-password")
1057: query = urllib.parse.urlencode({"scope": "project", "project": key, "onboarding": "token"})
1058: webbrowser.open(f"http://localhost:8080/settings/mcp?{query}")
1059: PY
1060: ```
1061: If headless, print both URLs directly (substituting validated `KB_PROJECT_KEY`):
1062: - Tab 1: `http://localhost:8080/settings/profile?onboarding=password#change-password`
1063: - Tab 2: `http://localhost:8080/settings/mcp?scope=project&project=<KEY>&onboarding=token`
1064: 
1065: ## 2. Final Handoff Summary (No Secrets in Chat)
1066: Report concisely to the user (NEVER read or paste `temp_password` into chat):
1067: 1. Project name, validated key (`KB_PROJECT_KEY`), and preset (`security` or `developer`).
1068: 2. Local Ollama confirmation status (only configure after explicit user approval).
1069: 3. Direct the human to read username `admin` and one-time `temp_password` from the operator-only `0600` file (`/run/kanban/bootstrap.json`) or human TTY, then delete the file after rotation.
1070: 4. Next human steps:
```

## `kanban/ops/llms_txt.py` (`L1618-L1636`) - Skill install anti-TOFU and symlink-safe CLAUDE.md guards
```text
1618:         "Install strictly inside repo (`.agents/skills/`, `AGENTS.md`). Never touch `~/` dotfiles unless asked.",
1619:         "",
1620:         "## 1. Download & Verify Skills",
1621:         "Verify `X-Kanban-Skill-Signature`/`sha256` against pinned upstream Ed25519 key or Cosign-verified `SHA256SUMS.txt` (`cosign.pub`) before writing files. Never trust same-response `public_key_ed25519` (TOFU):",
1622:         *download_lines,
1623:     ]
1624:     if prune_note:
1625:         lines.extend(["", prune_note])
1626:     lines.extend(
1627:         [
1628:             "",
1629:             "## 2. Safe Cross-Harness Symlinks",
1630:             "```bash",
1631:             "r=$(pwd -P); [ ! -L AGENTS.md ] && [ ! -L .agents ] && [ ! -L .claude ] || exit 1",
1632:             'case "$(realpath -m AGENTS.md)" in "$r"/*) ;; *) exit 1;; esac',
1633:             'case "$(realpath -m .claude)" in "$r"/*) ;; *) exit 1;; esac',
1634:             "[ ! -e CLAUDE.md ] || [ -L CLAUDE.md ] || exit 1",
1635:             "ln -sf AGENTS.md CLAUDE.md && mkdir -p .claude",
1636:             "[ ! -e .claude/skills ] || [ -L .claude/skills ] || exit 1",
```

## `kanban/ops/llms_txt.py` (`L2236-L2242`) - /llms-skills index Trust Anchor metadata warning
```text
2236:         f"- Signing Algorithm: {SKILL_SIGNING_ALG}",
2237:         f"- Key ID: `{key_id}`",
2238:         f"- Public Key (Ed25519, base64url): `{public_key_ed25519}`",
2239:         "- Trust Anchor: Verify `X-Kanban-Skill-Signature` / `sha256` against a pinned upstream release Ed25519 key or Cosign-verified `SHA256SUMS.txt` (`cosign.pub`); NEVER blindly trust `public_key_ed25519` returned in the same HTTP response (TOFU bypass).",
2240:         f"- JSON Catalog: `/api/v1/system/skills{qs}`",
2241:         f"- Compact Map: `/llms.txt{qs}`",
2242:         f"- Full Bundle: `/llms-full.txt{qs}`",
```

## `.agents/skills/kanban-admin/SKILL.md` (`L98-L102`) - STOR-03 mirror fix and ai_provider_configs.base_url guards
```text
98: 2. Identify the exact **Git commit SHA** or **ticket key** whose code change introduced the mismatch (e.g., renamed internal container hostname, updated bare-git mirror path under `STOR-03`, new required provider schema field, or stale runner registration after PKI rotation). If no code change caused the issue and an external host is down (`502`/`503`/timeout), **do not mutate admin settings** - halt and alert the user immediately.
99: 
100: ### Step 2 - Apply the Minimal Non-Gate Repair
101: 1. Mutate **only** the broken operational field (e.g., refreshing a broken repo mirror binding via `manage_cycles_and_modules(action="refresh_repo_binding")`). Before editing `ai_provider_configs.base_url`, obtain **explicit per-mutation user approval**, enforce a **strict host allowlist**, and reject any **HTTPS-to-HTTP downgrade**.
102: 2. Re-verify via `manage_workflow_interceptors(action="list", project="<KEY>")` that all transition gates remain `is_enabled: true` and `failure_policy: "fail_closed"`.
```

## `.agents/skills/kanban-admin/SKILL.md` (`L152-L152`) - Per-mutation approval and allowlist for ai_provider_configs.base_url
```text
152:    - Changing workspace preferences, switching approved AI models/providers for cost or capability policy (any `ai_provider_configs.base_url` edit requires explicit per-mutation user approval, a strict host allowlist, and zero HTTPS-to-HTTP downgrade), minting/revoking runner tokens, or overriding ticket provenance (`configure_workspace`, `manage_ai_and_agent_runners`, `override_ticket_provenance`).
```

## `.agents/skills/kanban-agent-manager/SKILL.md` (`L69-L69`) - Codex read-only sandbox flag
```text
69: 2. If an optional validator or native specialist (`backend-architect`, `ux-architect`, `ui-designer`, `security-engineer`, `reality-checker`) is needed, invoke it **natively by `TypeName`** on `Model="Gemini Helium (Low)"` (or external sandboxed `codex exec -s read-only -` for OpenAI Codex clean-room validation; never spawn a generic agent to `read_file` a persona `.md`, and never modify the verbatim `Reality Checker` prompt).
```

## `agent/tests/test_onboarding_casting_behavior.py` (`L56-L86`) - _assert_contained_non_symlink helper
```text
56: def _assert_contained_non_symlink(path: Path, root_resolved: Path, label: str) -> Path:
57:     """Assert path is not a symlink and resolves strictly inside root_resolved."""
58:     if path.is_symlink():
59:         msg = f"Refusing dial-down operation through symlinked {label}"
60:         raise RuntimeError(msg)
61:     resolved = path.resolve()
62:     if not resolved.is_relative_to(root_resolved):
63:         msg = f"Refusing dial-down operation outside repository root: {label}"
64:         raise RuntimeError(msg)
65:     return resolved
66: 
67: 
68: def _apply_idempotent_dial_down_to_level_1(repo_root: Path) -> None:
69:     """Apply Level 1 dial-down safely, refusing symlinks and paths outside repo_root."""
70:     root_resolved = repo_root.resolve()
71:     agents_dir = repo_root / ".agents"
72:     skills_dir = agents_dir / "skills"
73:     _assert_contained_non_symlink(agents_dir, root_resolved, ".agents")
74:     _assert_contained_non_symlink(skills_dir, root_resolved, ".agents/skills")
75:     if skills_dir.is_dir():
76:         for child in sorted(skills_dir.iterdir()):
77:             if child.name.startswith("kanban-"):
78:                 _assert_contained_non_symlink(child, root_resolved, child.name)
79:                 if child.is_dir():
80:                     shutil.rmtree(child)
81: 
82:     agents_md = repo_root / "AGENTS.md"
83:     _assert_contained_non_symlink(agents_md, root_resolved, "AGENTS.md")
84:     if agents_md.is_file():
85:         original = agents_md.read_text(encoding="utf-8")
86:         cleaned = _WORKFLOW_BLOCK_RE.sub("\n", original).strip()
```

## `agent/tests/test_onboarding_casting_behavior.py` (`L304-L338`) - Negative test refusing symlinks and outside targets
```text
304: def test_dial_down_refuses_symlinks_and_outside_targets(tmp_path: Path) -> None:
305:     """Negative/Security: dial-down refuses symlinked skill dirs, .agents/skills, and AGENTS.md."""
306:     import pytest  # noqa: PLC0415
307: 
308:     outside = tmp_path / "outside"
309:     outside.mkdir()
310:     sentinel = outside / "do-not-delete.txt"
311:     sentinel.write_text("KEEP", encoding="utf-8")
312: 
313:     repo_a = tmp_path / "repo_a"
314:     skills_a = repo_a / ".agents" / "skills"
315:     skills_a.mkdir(parents=True)
316:     (skills_a / "kanban-ticket").symlink_to(outside)
317:     with pytest.raises(RuntimeError, match=r"symlinked kanban-ticket"):
318:         _apply_idempotent_dial_down_to_level_1(repo_a)
319:     assert sentinel.read_text(encoding="utf-8") == "KEEP"
320: 
321:     repo_b = tmp_path / "repo_b"
322:     (repo_b / ".agents").mkdir(parents=True)
323:     (repo_b / ".agents" / "skills").symlink_to(outside)
324:     with pytest.raises(RuntimeError, match=r"symlinked \.agents/skills"):
325:         _apply_idempotent_dial_down_to_level_1(repo_b)
326:     assert sentinel.read_text(encoding="utf-8") == "KEEP"
327: 
328:     repo_c = tmp_path / "repo_c"
329:     repo_c.mkdir()
330:     outside_agents = outside / "AGENTS.md"
331:     outside_agents.write_text(
332:         "<!-- BEGIN THUMBS-UP-KANBAN WORKFLOW -->\nX\n<!-- END THUMBS-UP-KANBAN WORKFLOW -->\n",
333:         encoding="utf-8",
334:     )
335:     (repo_c / "AGENTS.md").symlink_to(outside_agents)
336:     with pytest.raises(RuntimeError, match=r"symlinked AGENTS\.md"):
337:         _apply_idempotent_dial_down_to_level_1(repo_c)
338:     assert "BEGIN THUMBS-UP-KANBAN WORKFLOW" in outside_agents.read_text(encoding="utf-8")
```
