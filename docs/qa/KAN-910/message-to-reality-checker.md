## Turn-1 Primary Source Files

| File | Range | Purpose |
| :--- | :--- | :--- |
| `scripts/drain_cancelled_gate_queue.py` | `#L765-L840` | Pure-stdlib YAML block scalar and mapping parser (`_consume_yaml_block_scalar`, `_parse_yaml_map`) |
| `scripts/drain_cancelled_gate_queue.py` | `#L1045-L1105` | MCP HTTP `initialize` handshake, `404` re-init, and `call_tool` |
| `scripts/drain_cancelled_gate_queue.py` | `#L1189-L1279` | Serialized concurrency=1 `_wait_for_no_pending_gates` and `_build_complete_work_args` |
| `scripts/drain_cancelled_gate_queue.py` | `#L1282-L1345` | `_process_single_ticket` transition, prefix strip, `complete_work`, and polling |
| `scripts/tests/test_drain_cancelled_gate_queue.py` | `#L885-L976` | Unit tests for YAML block scalars, immediate done/bounce, atomic cleanup, and SSE fallback |
| `docs/qa/KAN-910/unit-test-results.txt` | `#L1-L19` | Pytest `-W error` run (18 passed, 95% combined stmt+branch coverage) |
