## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/web/e2e/editor/sec-webui-002.spec.ts` | `L1-L142` | Test |
| `kanban/web/src/editor/media/__tests__/SEC_WEBUI_002.test.tsx` | `L1-L285` | Test |
| `kanban/web/src/editor/media/safeSvg.ts` | `L146-L208, L329-L335, L340-L395, L422-L497` | Primary Source |

---

# Reality Checker Verification Packet - KAN-694 (SEC-WEBUI-002)

Ticket: KAN-694 (`[SEC-WEBUI-002][HIGH] Client-side SVG use-element DAG guard bypassed by duplicate IDs and direct use-to-use chains`, `CWE-776`)
Branch: `fix/KAN-694-safe-svg-use-cycle` (branched cleanly from `e815794a`)

## Implemented Security Controls

1. **Tree-order First-ID Invariant (`kanban/web/src/editor/media/safeSvg.ts`):**
   - Updated `idMap` construction to preserve only the first element per `id` in DOM tree order (`if (id && !idMap.has(id)) idMap.set(id, el)`), eliminating duplicate-ID shadowing bypasses where trailing empty elements overwrote earlier cyclic or expanding elements.
2. **Direct `<use>`-to-`<use>` Chains & Originating `id` Cycle Detection (`evaluateUseTarget`):**
   - Seeded `initialAncestors` in the top-level `<use>` traversal with `useEl.getAttribute('id')` (and seeded `childAncestors` with `childUse.getAttribute('id')`) so self-referential and back-edge `<use>` cycles are immediately detected.
   - Added explicit `targetEl.localName.toLowerCase() === 'use'` handling inside `evaluateUseTarget` via `getUseTargetRefs(targetEl)` to follow both `href` and `xlink:href` targets on direct `<use>`-to-`<use>` chains (`querySelectorAll('use')` excludes `targetEl` itself), enforcing `SVG_USE_CYCLE`, `MAX_SVG_USE_DEPTH=4` (`SVG_USE_MAX_DEPTH`), and fast-fail `MAX_SVG_EXPANDED_NODES=500` (`SVG_EXPANSION_LIMIT_EXCEEDED`).
3. **Permitted `href` Tags & Paint `url()` / CSS Escape Sanitization:**
   - Restricted `href` and `xlink:href` attributes strictly to `use`, `linearGradient`, and `radialGradient` with valid local `#id` fragments.
   - Sanitized `fill`, `stroke`, `clip-path`, `marker`, `marker-start`, `marker-mid`, and `marker-end` via `decodeCssEscapes` (stripping CSS comments and decoding hex/backslash escapes) to strip non-fragment `url(...)` values and dangerous CSS tokens (`expression(`, `javascript:`, `@import`, `image-set(`) while preserving local `url(#id)` references.

## Evidence Artifacts in `docs/qa/KAN-694/`

- `git-diff.patch`: Complete scoped diff against `e815794a`.
- `unit-test-results.txt`: Full `@kanban/web` Vitest regression + coverage run (`324/324` files, `5057/5057` tests passed; `safeSvg.ts` `99.47%` stmts, `95.04%` branch, `100%` funcs, `99.46%` lines; overall `98.81%` stmts / `99.21%` lines).
- `build-check.txt`: Verbatim `typecheck`, `lint --max-warnings 0`, `check:api`, `build`, and `scripts.check_no_dashes --all` (`0` errors, `0` warnings).
- `screenshots/`: 6 annotated Playwright screenshots across `desktop` (`1440x900`), `tablet` (`1024x768`), and `mobile` (`390x844`) verifying both valid `url(#g1)` gradient SVGs and fail-closed `SVG_USE_CYCLE` rejection of direct `<use>`-to-`<use>` cycles (`6/6` E2E specs passed).
- `api-specialist-review.md`: `N/A - Pure Frontend Ticket`.
- `changed-files-manifest.txt`: SHA-256 manifest verified via `sha256sum -c`.
