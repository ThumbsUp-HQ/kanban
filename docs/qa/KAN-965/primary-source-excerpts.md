# KAN-965 Primary Source Excerpts (Verbatim from Disk)

## 1. ReportRenderBusyError -> HTTP 503 REPORT_RENDER_BUSY Mapping
File: `kanban/api/v1/reports.py` (`L162-L176`)
```python
162: async def _render_report_markdown(template_md: str, context: ReportContext) -> str:
163:     """Render report template in killable subprocess and map errors to RFC 7807 ProblemException."""
164:     try:
165:         return await render_sandboxed_template_async(template_md, context)
166:     except ReportRenderBusyError as exc:
167:         raise ProblemException(
168:             code="REPORT_RENDER_BUSY",
169:             status=503,
170:             title="Report Renderer Busy",
171:             detail=str(exc),
172:             headers={"Retry-After": "1"},
173:             retry_after_seconds=1,
174:         ) from exc
175:     except TimeoutError as exc:
176:         raise ProblemException(
```

## 1b. Test Assertion for HTTP 503 REPORT_RENDER_BUSY (test_reports_api_busy_oversized_and_deep_ast_rejection)
File: `kanban/tests/api/test_reports_security.py` (`L526-L538`)
```python
526:     # 4. Saturated render pool maps to 503 REPORT_RENDER_BUSY with Retry-After header
527:     async def _busy_render(*_args: object, **_kwargs: object) -> str:
528:         msg = "Report renderer is currently busy. Please retry shortly."
529:         raise ReportRenderBusyError(msg)
530: 
531:     monkeypatch.setattr("kanban.api.v1.reports.render_sandboxed_template_async", _busy_render)
532:     r_busy = await c_admin.post(
533:         f"/api/v1/workspaces/{api_env.workspace_id}/reports/preview",
534:         json={"template_markdown": "# Busy", "format": "MD"},
535:     )
536:     assert r_busy.status_code == 503
537:     assert r_busy.json()["code"] == "REPORT_RENDER_BUSY"
538:     assert r_busy.headers.get("retry-after") == "1"
```

## 2. Off-Event-Loop Dispatch of env.parse via asyncio.to_thread
File: `kanban/reports/sandbox.py` (`L350-L381`)
```python
350:     env = create_sandboxed_environment()
351:     try:
352:         ast_node = env.parse(template_str)
353:     except RecursionError as exc:
354:         msg = f"Template AST nesting depth exceeds maximum allowed limit of {max_ast_depth}."
355:         raise ValueError(msg) from exc
356: 
357:     _validate_ast_bounds(ast_node, max_depth=max_ast_depth, max_nodes=max_ast_nodes)
358: 
359: 
360: async def validate_template_syntax_async(
361:     template_str: str,
362:     *,
363:     max_template_size: int = MAX_TEMPLATE_SIZE_BYTES,
364:     max_ast_depth: int = MAX_TEMPLATE_AST_DEPTH,
365:     max_ast_nodes: int = MAX_TEMPLATE_AST_NODES,
366: ) -> None:
367:     """Validate template UTF-8 byte size, syntax, and AST bounds off the event loop."""
368:     encoded_len = len(template_str.encode("utf-8"))
369:     if encoded_len > max_template_size:
370:         msg = (
371:             f"Template size {encoded_len} bytes exceeds maximum allowed "
372:             f"cap of {max_template_size} bytes."
373:         )
374:         raise ValueError(msg)
375:     await asyncio.to_thread(
376:         validate_template_syntax,
377:         template_str,
378:         max_template_size=max_template_size,
379:         max_ast_depth=max_ast_depth,
380:         max_ast_nodes=max_ast_nodes,
381:     )
```

## 2b. Test Assertion for Off-Event-Loop Dispatch (test_validate_template_syntax_async_runs_off_event_loop)
File: `kanban/tests/reports/test_sandbox_hardening.py` (`L272-L293`)
```python
272: async def test_validate_template_syntax_async_runs_off_event_loop() -> None:
273:     """Verify validate_template_syntax_async offloads env.parse to a worker thread."""
274:     # Oversized UTF-8 rejected fast before thread dispatch
275:     emoji_tpl = "\U0001f680" * 40_000
276:     with pytest.raises(ValueError, match="exceeds maximum allowed cap"):
277:         await validate_template_syntax_async(emoji_tpl)
278: 
279:     def _slow_validate(tpl: str, **_kw: object) -> None:
280:         time.sleep(0.12)
281:         assert tpl == "ok"
282: 
283:     ticks = 0
284: 
285:     async def _ticker() -> None:
286:         nonlocal ticks
287:         for _ in range(5):
288:             await asyncio.sleep(0.02)
289:             ticks += 1
290: 
291:     with patch("kanban.reports.sandbox.validate_template_syntax", side_effect=_slow_validate):
292:         await asyncio.gather(validate_template_syntax_async("ok"), _ticker())
293:     assert ticks >= 3
```
