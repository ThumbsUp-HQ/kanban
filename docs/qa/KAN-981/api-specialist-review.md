Verdict: APPROVED

Branch Commit Audited: ce2265d86 (feat/KAN-981 pre-merge head; target-file SHA-256 digests anchored in docs/qa/KAN-981/changed-files-manifest.txt)

Round-2 API/Architecture Review Findings (KAN-981 / SEC-RESRC-001):

1. Stdlib-Only SVG Validation (`scripts/sync_wiki_bundle.py:14, 24-69, 151-211, 1221-1222`):
   - Uses Python stdlib `xml.etree.ElementTree` (`ET`) with zero new external dependencies.
   - `_validate_svg_bytes` rejects NUL bytes, UTF-16/UTF-32 BOMs, invalid UTF-8, and `<!DOCTYPE` / `<!ENTITY` declarations (`_SVG_DTD_RE`) prior to `ET.fromstring`, preventing DTD/XXE/entity-expansion vectors.
   - Enforces `<svg>` root local-name check (`_xml_local_name` strips namespaces/prefixes), rejects `_UNSAFE_SVG_TAGS` (e.g., `script`, `foreignobject`, `iframe`, `set`, `animate*`, `feimage`, `handler`), blocks `on*` event handler attributes, restricts `_SVG_URI_ATTRS` (`href`, `src`, `action`, `formaction`, `poster`) to `#` local fragments after control/whitespace stripping (defeating decoded entity schemes like `&#x6a;avascript:`), and validates both `style` attributes and `<style>` text (`_validate_svg_style`) after comment stripping.
   - Verified by 12 negative SVG payloads + clean SVG positive case in `scripts/tests/test_sync_wiki_bundle.py:451-485`.

2. `validate_server_url` Hardening (`docs/tickets/publish_to_board.py:154-185`):
   - Rejects query strings and fragments (`parsed.query or parsed.fragment`) and catches malformed/out-of-range ports via `parsed.port` (`ValueError`), alongside existing scheme, hostname, credential, control/surrogate, and loopback-only HTTP checks.
   - Verified by `scripts/tests/test_publish_to_board.py:71-74`.

3. Test Coverage, Static Checks, and Definition of Done (`docs/qa/KAN-981/`):
   - `unit-test-results.txt`: `75 passed in 3.53s` with `-W error --cov-branch` (0 warnings); branch coverage: `docs/tickets/publish_to_board.py` 96%, `scripts/drain_cancelled_gate_queue.py` 98%, `scripts/sync_wiki_bundle.py` 97% (TOTAL 98% - exceeds >=95% requirement).
   - `build-check.txt`: `ruff check .`, `ruff format --check .` (4953 files), and `mypy` (1949 files) all passed.
   - `secret_scan_gate.py --staged` exit 0; `node --check` and negative subprocess checks exit 0/expected rc 1.
   - Definition of Done in `docs/qa/KAN-981/message-to-reality-checker.md` remains fully satisfied.

---

Verdict: APPROVED

Branch Commit Audited: ce2265d86 (feat/KAN-981 pre-merge head; target-file SHA-256 digests anchored in docs/qa/KAN-981/changed-files-manifest.txt)

Round-1 Verification:
1. [CLOSED] HIGH - Regex-only SVG validation in scripts/sync_wiki_bundle.py: Replaced with _validate_svg_bytes (lines 188-210), _validate_svg_element (lines 164-185), _validate_svg_style (lines 156-161), and _xml_local_name (lines 151-153). Rejects NUL bytes, UTF-16/UTF-32 BOMs, non-UTF-8 bytes, and <!DOCTYPE / <!ENTITY declarations before strict xml.etree.ElementTree.fromstring parsing. Strips namespaces/prefixes to block unsafe tags (including script, foreignobject, set, animate*, feimage, handler, listener), rejects on* event attributes, requires decoded URI attributes (href, xlink:href, src, action, formaction, poster) to be same-document #fragments after stripping ASCII control/space/DEL characters, and validates <style> / style="". Regression tests in scripts/tests/test_sync_wiki_bundle.py:451-484 cover UTF-16, namespaced script, numeric entities, SMIL set, onclick, DTD/ENTITY, and external CSS url().
2. [CLOSED] LOW - validate_server_url in docs/tickets/publish_to_board.py: Lines 169-177 now reject query/fragment components and invalid ports (ValueError on parsed.port), verified by regression tests in scripts/tests/test_publish_to_board.py:71-74.

Diff Review (scripts/capture_qa_screenshots.mjs, scripts/drain_cancelled_gate_queue.py, docs/tickets/publish_to_board.py, docs/qa/KAN-981/):
- Hardcoded kb_session cookie fallback removed; SESSION_COOKIE required and validated; plaintext HTTP and ALLOW_CHROME_NO_SANDBOX=1 restricted to loopback hosts; legacy cookie masked as <REDACTED_LEGACY_COOKIE> in docs/qa/KAN-981/git-diff.patch.
- NoRedirectHandler, secret redaction, O_NOFOLLOW bounded file I/O, NETALERTXN canonical identifier guard, pandoc --sandbox, CLI path containment, and tightened RC contradiction/grade-A checks verified.

Findings Table (non-blocking defense-in-depth items for follow-up):

| Severity | File:Line | Exploit | Fix |
| --- | --- | --- | --- |
| LOW | scripts/sync_wiki_bundle.py:67-69, 156-161, 184-185 | CSS backslash escapes (e.g. @\69mport or \75rl(https://...)) or text after a child tag inside <style> (<style><x/>@import ...</style>) bypass _validate_svg_style because elem.text only reads the first text node and _UNSAFE_SVG_STYLE_RE does not normalize CSS escapes. | Reject backslashes inside _validate_svg_style (or decode CSS hex escapes before matching) and pass "".join(elem.itertext()) instead of elem.text. |
| LOW | scripts/sync_wiki_bundle.py:36-65 | Namespaced XHTML <h:img srcset="https://..."> is not blocked because img is not in _UNSAFE_SVG_TAGS and srcset is not in _SVG_URI_ATTRS. | Add srcset to _SVG_URI_ATTRS (or reject non-SVG/non-XLink elements) so external image loads via srcset are blocked. |
