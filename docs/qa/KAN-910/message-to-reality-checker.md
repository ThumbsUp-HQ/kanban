## Turn-1 Primary Source Files

| File | Range | Purpose |
| :--- | :--- | :--- |
| `scripts/drain_cancelled_gate_queue.py` | `#L385-L470` | Canonical RC report validation and bounded proof metadata scan |
| `scripts/drain_cancelled_gate_queue.py` | `#L695-L785` | Pure-stdlib InlineSafeDumper YAML subset parser |
| `scripts/drain_cancelled_gate_queue.py` | `#L850-L950` | MCP HTTP client with initialize handshake, 404 re-init, and 429/503 retries |
| `scripts/drain_cancelled_gate_queue.py` | `#L1045-L1140` | Serialized concurrency=1 pending-gate wait, complete_work, and poll loop |
| `scripts/tests/test_drain_cancelled_gate_queue.py` | `#L470-L565` | Unit tests for initialize, 404 re-init, YAML, SSE, 429/503, and fail-closed raw_text |
| `docs/qa/KAN-910/unit-test-results.txt` | `#L1-L40` | Pytest -W error run (17 passed, 93% branch+stmt coverage) |
