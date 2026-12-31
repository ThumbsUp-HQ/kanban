# KAN-921 Primary Source Excerpts (Verbatim)

## 1. `kanban/issues/workflow_service.py` (L1013-L1095)
```python
1013:     # 3-4. Post summary comment + COMMENT_CREATED BEFORE gate evaluation inside a savepoint
1014:     # so COMMENT_CREATED gets chain_seq = N and GATE_PENDING gets chain_seq = N + 1,
1015:     # while sync/deterministic hook failures roll back the comment & activity atomically.
1041:             await record_activity(
1046:                 event_type=ActivityEventType.COMMENT_CREATED,
1054:                 gate_hold = await _execute_hooks_or_gate(
1078:     # 5. Record WORK_COMPLETED immediately when ungated; defer onto verdict_json when held
1079:     if gate_hold is None:
1080:         await record_activity(
1085:             event_type=ActivityEventType.WORK_COMPLETED,
1090:     else:
1094:             cur_verdict["pending_complete_work"] = True
1095:             cur_verdict["verification_proof"] = verification_proof or {}
```

## 2. `kanban/api/v1/activity.py` (L42, L77)
```python
42:     order: Annotated[ActivityOrder, Query(description="Order by timestamp: asc or desc")] = "asc",
77:     order: Annotated[ActivityOrder, Query(description="Order by timestamp: asc or desc")] = "asc",
```

## 3. `kanban/services/activity_feed.py` (L530-L538, L747-L755)
```python
530:             stmt = stmt.where(
531:                 (ActivityRecord.recorded_at > c_ts)
532:                 | ((ActivityRecord.recorded_at == c_ts) & (ActivityRecord.chain_seq > c_seq))
533:             )
538:         stmt = stmt.order_by(ActivityRecord.recorded_at.asc(), ActivityRecord.chain_seq.asc())
747:             stmt = stmt.where(
748:                 (ActivityRecord.recorded_at > c_ts)
749:                 | ((ActivityRecord.recorded_at == c_ts) & (ActivityRecord.chain_seq > c_seq))
750:             )
755:         stmt = stmt.order_by(ActivityRecord.recorded_at.asc(), ActivityRecord.chain_seq.asc())
```

## 4. `kanban/tests/api/test_activity_causal_order.py` (3 Mandated Causal-Order Tests)
```python
146: async def test_gated_complete_work_causal_order_and_deferred_work_completed(
198:     assert "WORK_COMPLETED" not in pending_types
199:     # Last two events from complete_work: COMMENT_CREATED (N) then GATE_PENDING (N+1)
200:     assert pending_types[-2:] == ["COMMENT_CREATED", "GATE_PENDING"]
201:     assert pending_seqs[-1] == pending_seqs[-2] + 1
271:     assert tail_types == [
272:         "GATE_PENDING",
273:         "COMMENT_CREATED",
274:         "GATE_APPROVED",
275:         "ISSUE_STATE_CHANGED",
276:         "WORK_COMPLETED",
277:     ]
307: async def test_gated_complete_work_reject_stale_timeout_cancel_never_emit_work_completed(
409:         assert wc_count == []
412:         assert "pending_complete_work" not in (ex.verdict_json or {})
499: async def test_ungated_complete_work_causal_order(
529:     assert seqs == sorted(seqs)
530:     assert types == ["ISSUE_CREATED", "COMMENT_CREATED", "ISSUE_STATE_CHANGED", "WORK_COMPLETED"]
533: async def test_equal_timestamp_chain_seq_tie_breaking_cursor_and_public_share(
610:     assert len(asc_ids) == 6
611:     assert len(set(asc_ids)) == 6
612:     assert asc_seqs == sorted(asc_seqs)
613:     assert asc_ids[1:] == [str(u) for u in forced_ids]
630:     assert desc_ids == list(reversed(asc_ids))
```
