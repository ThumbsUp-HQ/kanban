# Verification Proof Packet: KAN-923

**Call `repo_read_file` / `repo_view_image` in parallel on the primary source, test, and proof files below to verify KAN-923.**

## Turn-1 Primary Source Files

| File | Range | Behavior Verified |
| :--- | :--- | :--- |
| `kanban/web/src/editor/clipboard/trustedTypes.ts` | `L19-L158` | Exports `ALLOWED_SVG_TAGS`, `SVG_LOCAL_FRAGMENT_URI_REGEXP` (`/^#[A-Za-z0-9_.:-]+$/`), `ALLOWED_SVG_ATTR` (safe SVG/XML diagram attrs, excluding `style`, `on*`, HTML-only attrs, SMIL timing attrs, and filter attrs), `SVG_URI_SAFE_ATTR` (excluding `href` and `xlink:href`), and `FORBIDDEN_SVG_TAGS` |
| `kanban/web/src/editor/clipboard/trustedTypes.ts` | `L213-L231` | Removes `USE_PROFILES: { svg: true, svgFilters: false }` and invalid `PARSER_MEDIA_TYPE: 'image/svg+xml' as never`; passes explicit `ALLOWED_TAGS`, `ALLOWED_ATTR`, `ADD_URI_SAFE_ATTR`, `ALLOW_DATA_ATTR: true`, `ALLOWED_URI_REGEXP`, `FORBID_TAGS`, `FORBID_ATTR: ['style']` |
| `kanban/web/src/editor/media/safeSvg.ts` | `L8-L19` | Imports and re-exports `ALLOWED_SVG_ATTR`, `ALLOWED_SVG_TAGS`, `FORBIDDEN_SVG_TAGS` and imports `SVG_LOCAL_FRAGMENT_URI_REGEXP`, `SVG_URI_SAFE_ATTR` from `trustedTypes.ts` (single source of truth) |
| `kanban/web/src/editor/media/safeSvg.ts` | `L188-L199` | Removes `USE_PROFILES: { svg: true, svgFilters: false }`; enforces identical explicit `ALLOWED_TAGS`, `ALLOWED_ATTR`, `ADD_URI_SAFE_ATTR`, `ALLOW_DATA_ATTR: true`, `ALLOWED_URI_REGEXP`, `FORBID_TAGS`, `FORBID_ATTR: ['style']` |
| `kanban/web/src/editor/clipboard/trustedTypes.test.ts` | `L180-L245` | Positive, negative, and boundary tests verifying camelCase tags (`linearGradient`, `radialGradient`, `clipPath`), `viewBox`, `gradientUnits`, `gradientTransform`, `data-style="solid"`, local `#p` refs, blocking `<script>`, `<foreignObject>`, `<filter>`, `<feGaussianBlur>`, `<feImage>`, `onload`, HTML-only attrs, SMIL timing attrs, external/data/`javascript:` URIs, and zero `USE_PROFILES` `console.warn` calls |
| `kanban/web/src/editor/media/safeSvg.test.ts` | `L66-L80` | Verifies `<style>` and inline `style=` are stripped while `data-style="solid"` survives under `ALLOW_DATA_ATTR: true` |
| `kanban/web/src/editor/media/safeSvg.test.ts` | `L425-L507` | Positive, negative, and boundary tests verifying valid SVG with `viewBox`, `linearGradient`, `radialGradient`, `clipPath`, `gradientUnits`, `gradientTransform`, local `href="#box"`, zero `USE_PROFILES` `console.warn` calls, and strict stripping of `<script>`, `<foreignObject>`, `<filter>`, `<feGaussianBlur>`, `<feImage>`, `onload`, `action`, `formaction`, `srcdoc`, SMIL timing attrs, and external/data/`javascript:` URIs |
| `docs/qa/KAN-923/unit-test-results.txt` | `L1-L51` | `PASSED 4/4 vitest 39/39` (`99.59%` Stmts, `96.4%` Branch, `100%` Funcs, `99.59%` Lines; `trustedTypes.ts` 100/98.38/100/100, `safeSvg.ts` 99.38/95.23/100/99.37) + consumer suite `3/3 58/58`, `use_profiles_warnings=0`, `EXIT=0` |
| `docs/qa/KAN-923/build-check.txt` | `L1-L43` | `PASSED 5/5 gates=0` (`typecheck`, `eslint --max-warnings 0` on all 4 touched files, `build`, `check_no_dashes --all`, `secret_scan_gate.py --full-history`) |
| `docs/qa/KAN-923/browser-console-log.txt` | `L1-L7` | `PASSED browser=chromium viewports=4 zero_mock=true bypassCSP=false`, `use_profiles_warnings=0`, `dompurify_warnings=0`, `page_errors=0`, `Total console warnings: 0`, `Total console errors: 0` |

## Definition of Done Mapping

| DoD Clause | Status | Evidence |
| :--- | :--- | :--- |
| Remove `USE_PROFILES: { svg: true, svgFilters: false }` from `safeSvg.ts` and `trustedTypes.ts` | DONE | `safeSvg.ts:188-199`, `trustedTypes.ts:213-231` |
| Enforce strict explicit `ALLOWED_TAGS` and `ALLOWED_ATTR` (excluding script, foreignObject, event handlers, HTML-only attrs, SMIL timing attrs, and SVG filters) | DONE | `trustedTypes.ts:19-158`, `trustedTypes.ts:217-223`, `safeSvg.ts:190-196` |
| Preserve `data-*` attributes and camelCase SVG tags/attrs (`linearGradient`, `radialGradient`, `clipPath`, `viewBox`, `gradientUnits`, `gradientTransform`) | DONE | `ALLOW_DATA_ATTR: true`, `SVG_URI_SAFE_ATTR`, verified in `trustedTypes.test.ts:200-213` and `safeSvg.test.ts:66-80,425-463` |
| Remove invalid `PARSER_MEDIA_TYPE: 'image/svg+xml' as never` and block non-fragment `href`/`xlink:href` at DOMPurify layer | DONE | `trustedTypes.ts:42,213-231`, `safeSvg.ts:190-199` |
| Unit tests >= 95% coverage, 0 failures, `console.warn` spy asserts 0 `USE_PROFILES` warnings | DONE | `docs/qa/KAN-923/unit-test-results.txt` (`99.59%` stmts, `96.4%` branch, `100%` funcs, `99.59%` lines, 39/39 + 58/58 passed) |
| Zero-mock Desktop 1440x900 Light/Dark, Tablet 1024x768 Light, and Mobile 390x844 Dark PNG screenshots of `KAN-1` drawer with 0 DOMPurify warnings | DONE | `docs/qa/KAN-923/screenshots/01-kan1-drawer-light-desktop.png`, `02-kan1-drawer-dark-desktop.png`, `03-kan1-drawer-light-tablet.png`, `04-kan1-drawer-dark-mobile.png`, `docs/qa/KAN-923/browser-console-log.txt` |
| `typecheck`, `lint`, `build`, `check_no_dashes --all`, and `secret_scan_gate.py --full-history` exit 0 | DONE | `docs/qa/KAN-923/build-check.txt` |
| Specialist reviews and commit-scoped diff patch | DONE | `docs/qa/KAN-923/ui-specialist-review.md` (APPROVED), `docs/qa/KAN-923/api-specialist-review.md` (`N/A - UI-Only Ticket`), `docs/qa/KAN-923/git-diff.patch` |

## Visual Proof (`docs/qa/KAN-923/screenshots/`)

Captured against a live local standalone `kanban.app:create_app` instance backed by ephemeral PostgreSQL `p6_70` with `bypassCSP=false` (real `POST /api/v1/projects` + `POST /api/v1/projects/KAN/issues` seeding `KAN-1` with a fenced SVG diagram containing `<linearGradient>`, `<use href="#badge">`, `<script>`, `<foreignObject>`, `<filter>`, `<feGaussianBlur>`, and `<feImage>`):

- `docs/qa/KAN-923/screenshots/01-kan1-drawer-light-desktop.png` (1440x900 Light, `blobImgs=1`, 0 console warnings, 0 console errors, 0 page errors)
- `docs/qa/KAN-923/screenshots/02-kan1-drawer-dark-desktop.png` (1440x900 Dark, `blobImgs=1`, 0 console warnings, 0 console errors, 0 page errors)
- `docs/qa/KAN-923/screenshots/03-kan1-drawer-light-tablet.png` (1024x768 Tablet Light, `blobImgs=1`, 0 console warnings, 0 console errors, 0 page errors)
- `docs/qa/KAN-923/screenshots/04-kan1-drawer-dark-mobile.png` (390x844 Mobile Dark, `blobImgs=1`, 0 console warnings, 0 console errors, 0 page errors)

## Specialist Reviews & Diff Artifacts

- `docs/qa/KAN-923/api-specialist-review.md` (`N/A - UI-Only Ticket`)
- `docs/qa/KAN-923/ui-specialist-review.md` (APPROVED by `ui-rev-923`, board `#30`)
- `docs/qa/KAN-923/git-diff.patch`
- `docs/qa/KAN-923/unit-test-results.txt`
- `docs/qa/KAN-923/build-check.txt`
- `docs/qa/KAN-923/browser-console-log.txt`
