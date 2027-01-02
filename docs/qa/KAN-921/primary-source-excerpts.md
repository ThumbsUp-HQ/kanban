# KAN-921 Primary Source Excerpts (Verbatim)

Generated programmatically from disk (`read_text().splitlines()`, 1-indexed) on `fix/kan921-r5`.

## 1. `kanban/issues/workflow_service.py` - `complete_work` (`COMMENT_CREATED` before `_execute_hooks_or_gate`, `WORK_COMPLETED` deferred when gated) (L1031-L1063, L1078-L1096)
```python
1031:     try:
1032:         async with session.begin_nested():
1033:             comment = IssueComment(
1034:                 workspace_id=caller.workspace_id,
1035:                 issue_id=issue.id,
1036:                 author_id=caller.principal_id,
1037:                 body_markdown=normalized_content,
1038:             )
1039:             session.add(comment)
1040:             await session.flush()
1041:             await record_activity(
1042:                 session,
1043:                 workspace_id=caller.workspace_id,
1044:                 object_id=issue.id,
1045:                 actor_principal_id=caller.principal_id,
1046:                 event_type=ActivityEventType.COMMENT_CREATED,
1047:                 payload={
1048:                     "comment_id": str(comment.id),
1049:                     "body_sha256": comment.body_sha256.hex() if comment.body_sha256 else "",
1050:                 },
1051:             )
1052: 
1053:             try:
1054:                 gate_hold = await _execute_hooks_or_gate(
1055:                     session,
1056:                     caller,
1057:                     issue,
1058:                     from_state,
1059:                     target_state,
1060:                     has_hooks=has_hooks,
1061:                     engine_if_match=if_match,
1062:                     is_complete_work=True,
1063:                     verification_proof=verification_proof,
# ... (kanban/issues/workflow_service.py L1078-L1096) ...
1078:     # 5. Record WORK_COMPLETED immediately when ungated; defer onto verdict_json when held
1079:     if gate_hold is None:
1080:         await record_activity(
1081:             session,
1082:             workspace_id=caller.workspace_id,
1083:             object_id=issue.id,
1084:             actor_principal_id=caller.principal_id,
1085:             event_type=ActivityEventType.WORK_COMPLETED,
1086:             payload=verification_proof or {},
1087:         )
1088:         # Auto-release active caller lease upon completion
1089:         await release_issue_lease(session, caller, str(issue.id), fencing_token=fencing_token)
1090:     else:
1091:         exec_row = await session.get(WorkflowTransitionExecution, gate_hold.execution_id)
1092:         if exec_row is not None:
1093:             cur_verdict = dict(exec_row.verdict_json or {})
1094:             cur_verdict["pending_complete_work"] = True
1095:             cur_verdict["verification_proof"] = verification_proof or {}
1096:             exec_row.verdict_json = cur_verdict
```

## 2. `kanban/api/v1/activity.py` - default `order="asc"` on issue and project endpoints (L35-L43, L68-L77)
```python
35: async def list_issue_activity(  # noqa: PLR0913, PLR0917
36:     issue_ref: str,
37:     caller: Annotated[PrincipalContext, Depends(get_principal)],
38:     session: Annotated[AsyncSession, Depends(get_rls_session)],
39:     tab: Annotated[
40:         ActivityTab, Query(description="Tab filter: all, comments, history, gates")
41:     ] = "all",
42:     order: Annotated[ActivityOrder, Query(description="Order by timestamp: asc or desc")] = "asc",
43:     limit: Annotated[int, Query(ge=1, le=100, description="Items per page (1..100)")] = 50,
# ... (kanban/api/v1/activity.py L68-L77) ...
68:     summary="List activity feed items across a project with RLS filtering",
69: )
70: async def list_project_activity(  # noqa: PLR0913, PLR0917
71:     project_ref: str,
72:     caller: Annotated[PrincipalContext, Depends(get_principal)],
73:     session: Annotated[AsyncSession, Depends(get_rls_session)],
74:     tab: Annotated[
75:         ActivityTab, Query(description="Tab filter: all, comments, history, gates")
76:     ] = "all",
77:     order: Annotated[ActivityOrder, Query(description="Order by timestamp: asc or desc")] = "asc",
```

## 3. `kanban/services/activity_feed.py` - `get_issue_activity` & `get_project_activity` ASC cursor and `order_by` (L644-L654, L884-L894)
```python
644:         else:
645:             stmt = stmt.where(
646:                 (ActivityRecord.recorded_at > c_ts)
647:                 | ((ActivityRecord.recorded_at == c_ts) & (ActivityRecord.chain_seq > c_seq))
648:             )
649: 
650:     if order == "desc":
651:         stmt = stmt.order_by(ActivityRecord.recorded_at.desc(), ActivityRecord.chain_seq.desc())
652:     else:
653:         stmt = stmt.order_by(ActivityRecord.recorded_at.asc(), ActivityRecord.chain_seq.asc())
654: 
# ... (kanban/services/activity_feed.py L884-L894) ...
884:         else:
885:             stmt = stmt.where(
886:                 (ActivityRecord.recorded_at > c_ts)
887:                 | ((ActivityRecord.recorded_at == c_ts) & (ActivityRecord.chain_seq > c_seq))
888:             )
889: 
890:     if order == "desc":
891:         stmt = stmt.order_by(ActivityRecord.recorded_at.desc(), ActivityRecord.chain_seq.desc())
892:     else:
893:         stmt = stmt.order_by(ActivityRecord.recorded_at.asc(), ActivityRecord.chain_seq.asc())
894: 
```

## 4. `kanban/workflows/async_gate.py` - reject path (zero `WORK_COMPLETED`) and approve path (`WORK_COMPLETED` after state change) (L1297-L1313, L1686-L1710)
```python
1297:             # Record GATE_REJECTED activity
1298:             async with _ephemeral_agent_write_scope(
1299:                 session,
1300:                 workspace_id=execution.workspace_id,
1301:                 issue_id=issue.id,
1302:                 actor_id=reject_actor_id,
1303:                 use_ephemeral_acl=bool(agent_def and agent_def.principal_id is not None),
1304:             ):
1305:                 await record_activity(
1306:                     session=session,
1307:                     workspace_id=execution.workspace_id,
1308:                     object_id=issue.id,
1309:                     actor_principal_id=reject_actor_id,
1310:                     event_type=ActivityEventType.GATE_REJECTED,
1311:                     payload=reject_activity_payload,
1312:                 )
1313: 
# ... (kanban/workflows/async_gate.py L1686-L1710) ...
1686:         ):
1687:             await record_activity(
1688:                 session=session,
1689:                 workspace_id=execution.workspace_id,
1690:                 object_id=issue.id,
1691:                 actor_principal_id=execution.invoking_principal_id,
1692:                 event_type=ActivityEventType.ISSUE_STATE_CHANGED,
1693:                 payload={
1694:                     "from_state_id": str(execution.from_state_id),
1695:                     "to_state_id": str(execution.to_state_id),
1696:                     "from_state": from_name,
1697:                     "to_state": to_name,
1698:                     "transition_execution_id": str(execution.id),
1699:                 },
1700:             )
1701:             if pending_complete_work:
1702:                 await record_activity(
1703:                     session=session,
1704:                     workspace_id=execution.workspace_id,
1705:                     object_id=issue.id,
1706:                     actor_principal_id=execution.invoking_principal_id,
1707:                     event_type=ActivityEventType.WORK_COMPLETED,
1708:                     payload=pending_verification_proof,
1709:                 )
1710: 
```

## 5. `kanban/web/src/features/activity/ActivitySection.tsx` - `compareTimelineAsc` and `All` tab merge/dedup (L82-L97, L469-L506)
```tsx
82: function compareTimelineAsc(a: SortableTimelineMeta, b: SortableTimelineMeta): number {
83:   if (a.timestampMs !== b.timestampMs) {
84:     return a.timestampMs - b.timestampMs;
85:   }
86:   if (a.chainSeq !== undefined && b.chainSeq !== undefined && a.chainSeq !== b.chainSeq) {
87:     return a.chainSeq - b.chainSeq;
88:   }
89:   if (a.chainSeq !== undefined && b.chainSeq === undefined) {
90:     return -1;
91:   }
92:   if (a.chainSeq === undefined && b.chainSeq !== undefined) {
93:     return 1;
94:   }
95:   return a.originalIndex - b.originalIndex;
96: }
97: 
# ... (kanban/web/src/features/activity/ActivitySection.tsx L469-L506) ...
469:   const sortedAllTimeline = useMemo<readonly UnifiedTimelineEntry[]>(() => {
470:     const entries: UnifiedTimelineEntry[] = [];
471:     let idx = 0;
472: 
473:     for (const item of activityItems) {
474:       if (item.event_type === 'COMMENT_CREATED') {
475:         const cid = extractActivityCommentId(item);
476:         const hydrated = cid ? commentsById.get(cid) : undefined;
477:         const isTombstoned = (hydrated?.deleted ?? false) || (item.comment?.deleted ?? false);
478:         if (hydrated && !isTombstoned) {
479:           continue;
480:         }
481:       }
482:       entries.push({
483:         kind: 'activity',
484:         key: `act:${item.id}`,
485:         timestampMs: parseTimestampMs(item.created_at),
486:         chainSeq: item.chain_seq,
487:         originalIndex: idx++,
488:         item,
489:       });
490:     }
491: 
492:     for (const comment of comments) {
493:       const meta = commentCreatedMetaById.get(comment.id);
494:       const effectiveCreatedAt = meta?.created_at ?? comment.created_at;
495:       entries.push({
496:         kind: 'comment',
497:         key: `comment:${comment.id}`,
498:         timestampMs: parseTimestampMs(effectiveCreatedAt),
499:         chainSeq: meta?.chain_seq,
500:         originalIndex: idx++,
501:         comment,
502:       });
503:     }
504: 
505:     return entries.sort(compareTimelineAsc);
506:   }, [activityItems, comments, commentsById, commentCreatedMetaById]);
```
