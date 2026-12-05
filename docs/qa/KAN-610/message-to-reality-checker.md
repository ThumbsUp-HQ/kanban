# Verification Packet: KAN-610

- **UI / API Specialist Gate:** N/A - Non-UI / Non-API Ticket (Jira ADF to canonical GFM Markdown importer hardening).

## Definition of Done to Proof Mapping

1. Extend `adf_to_markdown` in `kanban/importer/jira_importer.py` (`inlineCard`/`blockCard`/`embedCard`, `mention`, `emoji`, `hardBreak`, `table`/`tableRow`/`tableHeader`/`tableCell`, `mediaSingle`/`mediaGroup`/`media`, `codeBlock` fence sizing & language validation, link mark URL sanitization, `MAX_ADF_DEPTH = 64`, `MAX_ADF_NODES = 10_000`, lone UTF-16 surrogate rejection):
   - Proof: `docs/qa/KAN-610/git-diff.patch`
   - Proof: `docs/qa/KAN-610/adf-conversion-samples.json`
2. Unit and integration tests in `kanban/tests/importer/test_jira_adf_markdown.py` and `kanban/tests/importer/test_multi_source_importers.py` with >=95% coverage on `kanban.importer.jira_importer`:
   - Proof: `docs/qa/KAN-610/unit-test-results.txt` (27 passed, 97% coverage)
3. Lint, format, type-check, and dash hygiene checks pass:
   - Proof: `docs/qa/KAN-610/build-check.txt`
4. File integrity manifest:
   - Proof: `docs/qa/KAN-610/changed-files-manifest.txt` (`sha256sum -c` verified)
