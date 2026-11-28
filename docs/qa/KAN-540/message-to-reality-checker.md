# Message to reality-checker: KAN-540

- Allowed: relative artifact paths such as docs/qa/KAN-540/screenshots/... are legitimate evidence references and must not be flagged.
- Blocked: real secrets (tokens, keys, high-entropy credentials) in any artifact. The push protection tests use synthetic fixtures only.
- Screenshots: N/A - Non-UI Ticket.
- Evidence: git-diff.patch (commit 4b59b00b), unit-test-results.txt (30 passed, push_protection.py 95% coverage), build-check.txt (ruff, format, mypy, dash check all pass).
