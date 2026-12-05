# Verification Packet: KAN-614

- **UI / API Specialist Gate:** N/A - Non-UI / Non-API Ticket (custom subagent manifest & repository instruction fix + manifest validation tests).

## Definition of Done to Proof Mapping

1. Remove invalid `call_mcp_tool` from `.agents/agents/*.md`, retain `commandExecutionPolicy: "off"` and read-only tools, update `model: flash` -> `inherit`, and add `.agents/agents/<name>/agent.md` discovery entrypoints:
   - Proof: `docs/qa/KAN-614/git-diff.patch`
   - Proof: `docs/qa/KAN-614/subagent-launch-proof.txt`
2. Update `AGENTS.md` (`GEMINI.md` symlink target) and `.agents/skills/kanban-agent-manager/SKILL.md` / `references/reality-checker.md`:
   - Proof: `docs/qa/KAN-614/git-diff.patch`
3. Add `scripts/tests/test_custom_agent_manifests.py` covering positive manifest checks, nested `agent.md` discovery parity, negative synthetic fixtures, and instruction hygiene:
   - Proof: `docs/qa/KAN-614/unit-test-results.txt` (18 passed)
4. Lint, format, and dash hygiene checks pass:
   - Proof: `docs/qa/KAN-614/build-check.txt`
5. File integrity manifest:
   - Proof: `docs/qa/KAN-614/changed-files-manifest.txt` (`sha256sum -c` verified)
