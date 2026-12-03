# UI / UX Specialist Audit: KAN-598

- **Ticket:** `KAN-598` (`[KB-DOCS-FAIR-COMPARISON-PRIVACY-SPARKLE] Fair Generic Feature Comparison + Skeptic FAQ, Zero-Telemetry Privacy Pledge & Realistic Inline Autocomplete Timeouts`)
- **Specialist Role:** `ux-architect` (ArchitectUX)
- **Audited Merge Commit:** `6afed49cdd7f800bd7b5dd6ba58a81c58f12f38c`
- **Audited Artifacts & Source Files:**
  - `docs/qa/KAN-598/git-diff.patch`
  - `docs/qa/KAN-598/unit-test-results.txt`
  - `docs/qa/KAN-598/doc-audit.txt`
  - `docs/qa/KAN-598/build-check.txt`
  - `docs/qa/KAN-598/cli-validation.txt`
  - `docs/qa/KAN-598/message-to-reality-checker.md`
  - `kanban/web/src/editor/sparkle/sparkleClient.ts`
  - `kanban/web/src/editor/sparkle/SparkleCompletionPlugin.ts`
  - `kanban/web/src/editor/sparkle/sparkleMachine.ts`
  - `kanban/web/src/editor/sparkle/sparkle.css`
  - `kanban/web/src/editor/sparkle/index.ts`
  - `kanban/web/src/editor/sparkle/__tests__/sparkleClient.test.ts`
  - `kanban/web/src/editor/sparkle/__tests__/SparkleCompletionPlugin.test.ts`
  - `agent/sparkle/pipeline.py`
  - `agent/providers/ollama.py`
  - `README.md`
  - `deploy/dockerhub/README.md`
  - `docs/FEATURE_COMPARISON.md`
  - `thumbs-up-kanban.wiki/Feature-Comparison.md`
  - `kanban/web/src/features/docs-center/wikiManifest.ts`
  - `kanban/web/src/features/docs-center/DocsCenterPage.tsx`
  - `kanban/tests/test_feature_comparison_parity.py`

---

## 1. Inline Editor AI Autocomplete (`Sparkle`) Timeout Ergonomics & Zero-Jitter State Contract

### 1.1 Provider-Aware Client & Pipeline Timeout Alignment (`1500ms` Cloud / `3000ms` Local Ollama)
- **Client Budget Resolution (`sparkleClient.ts:51-77`):** `resolveSparkleTimeoutMs` replaces the unrealistic hardcoded `200ms` abort cutoff with `DEFAULT_SPARKLE_CLOUD_TIMEOUT_MS = 1500` for cloud providers (`openai`, `gemini`, `cloud`) and `DEFAULT_SPARKLE_OLLAMA_TIMEOUT_MS = 3000` for `ollama`, `local`, or unspecified `providerKind`, while honoring explicit finite positive `timeoutMs` overrides. Defaulting unspecified `providerKind` to `3000ms` on the client is an important UX safeguard: it prevents the browser `AbortController` from prematurely severing an SSE stream while a workspace-configured local Ollama model is still within its server-side `3,000ms` TTFT / `3.25s` pipeline budget (`agent/sparkle/pipeline.py:126-168`).
- **Ollama Reasoning Suppression (`agent/providers/ollama.py:857-901`):** `OllamaProvider.stream_complete()` now sends `"think": False` (with automatic HTTP 400 fallback retry if an older Ollama server rejects `"think"`), `options.num_ctx = min(settings.num_ctx, 4096)`, and `options.num_predict`. This eliminates multi-second hidden reasoning stalls and 64k KV-cache allocation delays on `qwen3` / `gemma4` models so first tokens arrive within interactive typing pauses.

### 1.2 Clean Cancellation, Zero Layout Shift & Ghost-Text Hygiene Across `1.5s` / `3.0s` Windows
- **Zero Layout Shift During `FETCHING` (`SparkleCompletionPlugin.ts:192-203`, `493-504`, `662`):** While waiting up to `1,500ms` or `3,000ms` in `FETCHING`, ProseMirror decorations remain `DecorationSet.empty` and `.sparkle-badge` stays hidden (`display: none` via `updateBadgePosition(null)`). No inline spinner or placeholder node is injected into the document flow, guaranteeing `0px` Cumulative Layout Shift (CLS) while typing in `summary`, `description`, `comment`, `sticky`, or `doc` surfaces.
- **Deterministic Superseded-Typing & Selection Cancellation:**
  - Typing any printable character while `localMachine.name === 'FETCHING'` (`SparkleCompletionPlugin.ts:607-624`) immediately calls `abortPriorRequest()`, cancelling the in-flight `AbortController`, releasing the `timeoutId` timer and signal listener in `sparkleClient.ts:204-209, 330-332`, transitioning `FETCHING -> TYPING`, and restarting the `320ms` debounce window.
  - Expanding a text selection (`!view.state.selection.empty` at `lines 595-600`, `666-669`) or unmounting the editor/drawer (`destroy()` at `lines 672-688`) clears both the debounce timer and any active `AbortController` and removes `.sparkle-badge` and `.sparkle-sr-only` DOM elements cleanly.
- **Stale Caret Guard & Silent Fault Recovery (`SparkleCompletionPlugin.ts:518-590`):**
  - Because `1,500ms` / `3,000ms` windows give users more time to reposition the caret via mouse or arrow keys while a request is in flight, `SparkleCompletionPlugin.ts:519` strictly verifies `currentSelection.empty && currentSelection.from === pos` before entering `READY_BLINKING`. If the cursor moved, the late response is discarded and the machine resets to `IDLE` without flashing stale ghost text at the wrong offset.
  - Timeouts (`status: 'timeout'`), scrubbed secrets (`status: 'secret_scrubbed'`), empty completions, and aborted fetches (`catch` guarded by `!editorView.isDestroyed`) reset silently to `IDLE` with zero disruptive error banners or orphaned `.sparkle-ghost` widgets.
- **Accessibility, Reduced Motion & Anti-XSS:**
  - Ghost text renders exclusively via `span.textContent = suggestion` (`line 133`) with `aria-hidden="true"`, paired with `.sparkle-sr-only` (`role="status"`, `aria-live="polite"`) announcing `"Suggestion available. Press Tab to accept."` (`lines 446-451`, `548-550`).
  - `sparkle.css:40-58` disables pulse animations under `@media (prefers-reduced-motion: reduce)` and substitutes a calm `--focus-ring` glow.
  - Accepting via `Tab`, badge click, or proximity right-click (`contextMenuMatrix.ts`) closes ProseMirror history (`closeHistory(tr)` at `line 90`) so `Ctrl/Cmd+Z` reverts the entire suggestion in a single undo step.

---

## 2. Information Architecture, Privacy Callout & Skeptic's FAQ Readability

### 2.1 Zero-Telemetry Privacy & Data Collection Callout (`README.md` & `deploy/dockerhub/README.md`)
- **Visual Placement & Scannability:** Placed immediately beneath the hero value proposition (`README.md:14`, `deploy/dockerhub/README.md:7`) above navigation links and screenshots, where evaluators and security reviewers scan first.
- **Cross-Surface Markdown Compatibility:** Uses standard GFM blockquote syntax (`> **Privacy & Data Collection:** We request your permission to collect the following data: nothing. ...`) rather than GitHub-proprietary alert syntax so it renders identically on GitHub, Docker Hub (which strips Mermaid and unsupported extensions), and in-app Markdown viewers.
- **Technical Specificity Without Buzzwords:** Pairs the verbatim zero-collection pledge with the concrete browser enforcement mechanism (`Content-Security-Policy` `connect-src 'self' wss:`), giving security architects an immediately verifiable invariant.

### 2.2 Plain-English Terminology & Fair Competitor Framing (`README.md` & `docs/FEATURE_COMPARISON.md`)
- **Jargon De-Escalation:** Internal architecture terms are cleanly translated into standard industry labels for first-time evaluators while retaining exact architectural terms in parentheses where helpful for deep-dive readers:
  - `"Cursor Sparkle FIM (<120ms)"` -> `"Inline Editor AI Autocomplete"`
  - `"Universal Object Graph"` -> `"Unified Cross-Entity Object Graph (Universal Object Graph)"`
  - `"AAL2 Step-Up"` -> `"Multi-Card Auth Studio + Hardware MFA Step-Up (AAL2)"`
  - `"LOD Tiers"` -> `"Token-Efficient Detail Tiers"` / `"Compact Response Detail Tiers (LOD)"`
  - `"Zero-Shell Pipe Harnesses"` -> `"direct stdin-pipe CLI runners (zero-shell execve)"`
- **Balanced Competitor Attribution:** Both the 7-column `README.md` summary matrix (including Linear alongside Jira Cloud, Plane, GitHub Projects, and Vibe Kanban) and the 9-column `docs/FEATURE_COMPARISON.md` 50-feature matrix fairly credit Atlassian Rovo (`💸`), Plane AI (`💰`), Linear AI (`💰`), and GitHub Copilot (`🔐` / `💸`) for prompt/chat/triage/IDE generation, clearly distinguishing BYOK web-editor ghost-text completion and clarifying `<20ms` server RLS context retrieval versus `1,500ms`/`3,000ms` LLM generation budgets.

### 2.3 Skeptic's FAQ & In-App Docs Center Hydration (`wikiManifest.ts` & `DocsCenterPage.tsx`)
- **Information Hierarchy:** Positioning `## Skeptic's FAQ & Methodology Notes` (`docs/FEATURE_COMPARISON.md:111-129`) directly between Section 5 (the 50-capability matrix) and Section 6 (`When 👍kanban Is Not the Right Fit`) creates a cohesive, high-trust narrative flow: capability matrix -> scoring methodology & latency/security verification answers -> explicit non-goals (`❌` rows) and companion/dedicated tool routing.
- **In-App Wiki Sync & Responsive Navigation:**
  - `thumbs-up-kanban.wiki/Feature-Comparison.md` matches `docs/FEATURE_COMPARISON.md` (`lines 2..155`) 100% line-for-line.
  - `kanban/web/src/features/docs-center/wikiManifest.ts` (`lines 920-985`) includes the regenerated `feature-comparison` chapter with all `level: 2` and `level: 3` section anchors (`skeptics-faq-methodology-notes` and its four H3 question headings).
  - In `DocsCenterPage.tsx`, these `sections` hydrate the right-hand Table of Contents outline on Desktop (`1440x900`), collapse cleanly on Tablet (`768x1024`) and Mobile (`390x844`, using the focus-trapped mobile chapters drawer with `Escape` dismissal and `prefers-reduced-motion` anchor scrolling), and index cleanly in instant client-side `searchDocs()`.
- **Typography Hygiene:** Zero Unicode em-dashes (`U+2014`) or en-dashes (`U+2013`) exist across any touched documentation, wiki, or TypeScript file (`check_no_dashes` and `test_feature_comparison_parity.py` verified).

Verdict: APPROVED
