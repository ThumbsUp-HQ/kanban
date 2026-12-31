# KAN-965 Primary Source Excerpts (Verbatim)
## `kanban/reports/sandbox.py` (`L301-L310`, `L525-L539`)
```python
301: def _get_render_semaphore(
302:     loop: asyncio.AbstractEventLoop | None = None,
303: ) -> asyncio.Semaphore:
304:     """Return the per-event-loop bounded semaphore guarding report subprocesses."""
305:     active_loop = loop if loop is not None else asyncio.get_running_loop()
306:     sem = _RENDER_SEMAPHORES.get(active_loop)
307:     if sem is None:
308:         sem = asyncio.Semaphore(MAX_CONCURRENT_RENDERS)
309:         _RENDER_SEMAPHORES[active_loop] = sem
310:     return sem
525: def _apply_posix_rlimit(res_attr: str, target_limit: int) -> None:
526:     """Clamp and apply a POSIX resource limit; fail closed on any enforcement error."""
527:     rlimit_const = getattr(resource, res_attr, None)
528:     if rlimit_const is None:
529:         msg = f"Required POSIX resource limit '{res_attr}' is unavailable."
530:         raise RuntimeError(msg)
531:     try:
532:         _, cur_hard = resource.getrlimit(rlimit_const)
533:         effective = (
534:             min(target_limit, cur_hard) if cur_hard != resource.RLIM_INFINITY else target_limit
535:         )
536:         resource.setrlimit(rlimit_const, (effective, cur_hard))
537:     except (OSError, ValueError) as exc:
538:         msg = f"Failed to enforce sandbox resource limit {res_attr}."
539:         raise RuntimeError(msg) from exc
```
## `kanban/reports/sandbox.py` (`L773-L775`, `L792-L795`, `L879-L889`, `L940-L956` subset)
```python
773: def _raise_worker_failure(stderr_bytes: bytes, returncode: int | None) -> None:
774:     """Translate structured child stderr failure or signal termination into safe exceptions."""
775:     scrubbed_stderr = scrub_text(stderr_bytes.decode("utf-8", errors="replace"))
792:             if err_type == "RuntimeError":
793:                 logger.warning("Report worker runtime failure: %s", scrubbed_stderr[:1000])
794:                 msg = "Report rendering failed unexpectedly."
795:                 raise ValueError(msg)
879:     except asyncio.CancelledError:
880:         _kill_process_group(proc)
881:         with contextlib.suppress(ProcessLookupError, OSError):
882:             await proc.wait()
883:         raise
884:     except TimeoutError as err:
885:         _kill_process_group(proc)
886:         with contextlib.suppress(ProcessLookupError, OSError):
887:             await proc.wait()
888:         timeout_msg = f"Report rendering exceeded timeout ceiling of {timeout_seconds}s."
889:         raise TimeoutError(timeout_msg) from err
940:     semaphore = _get_render_semaphore()
941:     acquired = False
942:     try:
943:         try:
944:             async with asyncio.timeout(queue_timeout_seconds):
945:                 await semaphore.acquire()
946:             acquired = True
947:         except TimeoutError as err:
948:             busy_msg = "Report renderer is currently busy. Please retry shortly."
949:             raise ReportRenderBusyError(busy_msg) from err
955:         if acquired:
956:             semaphore.release()
```
## `kanban/api/v1/reports.py` (`L88`, `L95`, `L102`, `L110`, `L445-L451`, `L455-L468`)
```python
88:     if workspace_id is not None and not boundary.allows_workspace(workspace_id):
95:     if project_id is not None and not boundary.allows_project(project_id):
102:     if require_unscoped_workspace and _is_project_restricted(boundary):
110:     if (boundary.capability_mask & req_mask) != req_mask:
445:     if len(found_map) != len(unique_ids):
446:         raise ProblemException(
447:             code="FORBIDDEN", status=403,
455:         if project_id is not None and iss_proj_id != project_id:
456:             raise ProblemException(
457:                 code="FORBIDDEN", status=403,
462:         if boundary is not None and not boundary.allows_project(iss_proj_id):
463:             raise ProblemException(
464:                 code="KEY_SCOPE_VIOLATION", status=403,
```
