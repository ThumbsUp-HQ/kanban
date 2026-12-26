# Docs/UX Specialist Review (Round 2): KAN-886

- **Ticket:** `KAN-886` (`[KB-DOCS-NONGOAL-TELEMETRY-AUDIT]` Round 2 Remediation)
- **Worktree / Commit:** `swarm-b-docs-6dec15ff` (`b0be4b11d2376c49b0520ccbf87b82645953a151`)
- **Reviewer Role:** `ux-architect` (ArchitectUX, read-only `read_file` sandbox)
- **Deferred `merge-ci` Scope:** External wiki commit & push (`thumbs-up-kanban.wiki/Feature-Comparison.md`) and visual `ui-designer` sign-off on `KAN-886` PNGs will execute once after `b-a11y` merges CSS fixes and `merge-ci` recaptures screenshots.

## Round 1 Blocking Defects Confirmation

1. **`docs/qa/KAN-886/message-to-reality-checker.md` citation path parity - RESOLVED:**
   - `docs/qa/KAN-886/message-to-reality-checker.md:23` now matches `docs/qa/KAN-886/telemetry-research-citations.md` 1:1:
     - `makeplane/plane@6f1405541db8882ba343e8cf428ad1f56568735c`: `apps/api/plane/license/models/instance.py#L34-L35`, `apps/api/plane/utils/otlp_endpoints.py#L19`, `apps/api/plane/license/bgtasks/telemetry_metrics.py#L80-L81`.
     - `BloopAI/vibe-kanban@09576b3e6589abe3ee11d090fc1abd506bc39272`: `README.md#L118-L119`, `Dockerfile#L5-L13,L37-L47`, `packages/web-core/package.json#L45-L46,L75`.
     - `openai/symphony@be10a1b79df723d6d7612b5651c8522704dafb2e`: `SPEC.md` Sections 3.1 & 13.5, `elixir/mix.exs`.
2. **Prose wording & `connect-src` cross-doc alignment - RESOLVED:**
   - `docs/qa/KAN-886/message-to-reality-checker.md:15` accurately describes `README.md:384-397` as a prose sentence under `## Honest Scope and Intentional Non-Goals`.
   - `README.md:12` privacy pledge now aligns with `docs/FEATURE_COMPARISON.md:137,168`: `connect-src 'self' wss://<authority>` when `KB_PUBLIC_ORIGIN` is configured, `'self' wss:` baseline fallback.
3. **`docs/qa/KAN-886/build-check.txt` exact CLI commands & exit codes - RESOLVED:**
   - `docs/qa/KAN-886/build-check.txt:1-101` records all 13 explicit `$ <command>` invocations (plus `9b`) with individual `EXIT=0` codes, including `pnpm --dir kanban/web lint`, `eslint --max-warnings 0` on both edited E2E specs, `check_no_dashes.py --all`, and `secret_scan_gate.py` (`--full-history` and `--staged`).
4. **`docs/qa/KAN-886/test-results.json` isolation - RESOLVED:**
   - `docs/qa/KAN-886/test-results.json:1-518` confirms an isolated Playwright run strictly executing `e2e/docs/feature-comparison-telemetry.spec.ts` across `desktop`, `tablet-portrait`, and `mobile` with `"expected": 6, "skipped": 0, "unexpected": 0, "flaky": 0`.

## Non-Blocking Note

- Symmetric telemetry rubric (`OpenAI Symphony` `❌`, `👍kanban` `❌`, `Vibe Kanban` `⚠️`), external wiki SHA-256 sync, and zero Unicode dashes remain intact; visual `ui-designer` review of the recaptured 15 PNGs remains gated on `merge-ci` after `b-a11y` merges CSS fixes.

**KAN-886 Verdict: `APPROVED`**

---

# UI Specialist Review (Round 5): KAN-886

**Reviewer:** `ui-designer` (native custom subagent)
**Worktree:** `swarm-merge-ci-f6cc644c`
**Verdict:** `APPROVED`

## Artifacts Inspected
- `docs/qa/KAN-886/screenshots/03-sec6-routing-row-7-cols-3-4-light-mobile.png`
- `docs/qa/KAN-886/screenshots/02-sec6-telemetry-cols-7-9-light-mobile.png`
- `docs/qa/KAN-886/screenshots/04-faq-telemetry-nuances-light-mobile.png`

## Round 4 Blocker Confirmed Resolved
1. **Mobile Routing Table Prose Wrapping (`03-sec6-routing-row-7-cols-3-4-light-mobile.png`):** Resolved. Rows 4-7 wrap cleanly as readable multi-line mobile text with zero blank rows and crisp spacing. Row 7 Column 4 (highlighted by `#1`) displays the full guidance in frame: `Keep 👍kanban zero-telemetry (connect-src 'self' wss://<authority> via KB_PUBLIC_ORIGIN and KB_AIR_GAP_MODE=true); collect infrastructure metrics at your reverse proxy or container host via OpenTelemetry/Prometheus, or self-host Umami/Plausible behind your own domain if web analytics are required.`
2. **Accurate Scrolled Captions Verified:**
   - `02-sec6-telemetry-cols-7-9-light-mobile.png`: Sticky `128px` Col 1 (`Telemetry & Usage Data Collection`) + `OpenAI Symphony` (`❌`, `#1`) + `Businessmap` (`✅`) are cleanly visible and aligned; caption accurately specifies `Cols 7-8` (`Col 9 sits right of 390px`).
   - `04-faq-telemetry-nuances-light-mobile.png`: Clean framing below sticky mobile header; caption accurately specifies `(Jira, Plane, GitHub in frame)`.

## Non-Blocking Notes (Carried Forward as Future Polish Only)
- Badge `1` slightly touches `"provals."` in `03-sec6-routing-row-7-cols-3-4-light-mobile.png` and `"ound"` in `04-faq-telemetry-nuances-light-mobile.png`.
- Minor mid-token/brand wraps remain on tablet/mobile (`connect-src` / `'self' wss://<authority>` in `03-sec6-routing-row-7-cols-3-4-light-mobile.png`, `/god-` / `mode` in `04-faq-telemetry-nuances-light-mobile.png`, and `👍` / `kanban` in `04-faq-telemetry-nuances-light-tablet-portrait.png`).

---

**`KAN-909` `05-config-reference-cols-3-4-dark-mobile.png` Sanity Confirmation:** **PASS** - all four `/run/secrets/*` `Default` pills (`kanban_db_password`, `kanban_migrator_password`, `kanban_master_kek`, `kanban_valkey_password`) render cleanly with high dark-mode contrast and zero sticky obstruction, while the starting edge of Column 4 (`Description`) peeks visibly under the right scroll-fade cue. (`KAN-909` remains `APPROVED`.)
