# KAN-963 Primary Source Excerpts (Verbatim Line-Numbered)

## 1. Fail-Closed Depth and Cycle Handling: `kanban/security/scrubber.py:1162-1164, 1439-1484`

```python
  1162	_DEFAULT_MAX_SCRUB_DEPTH: Final[int] = 64
  1163	_REDACTED_MAX_DEPTH: Final[str] = "[REDACTED:MAX_DEPTH_EXCEEDED]"
  1164	_REDACTED_CYCLE: Final[str] = "[REDACTED:CYCLE]"
```

```python
  1439	def _scrub_recursive(  # noqa: PLR0911
  1440	    value: Any,  # noqa: ANN401
  1441	    extra_secrets: tuple[str, ...],
  1442	    *,
  1443	    depth: int = 0,
  1444	    max_depth: int = _DEFAULT_MAX_SCRUB_DEPTH,
  1445	    seen: set[int] | None = None,
  1446	) -> Any:  # noqa: ANN401
  1447	    if value is None or isinstance(value, (bool, int, float)):
  1448	        return value
  1449	    if depth >= max_depth:
  1450	        return _REDACTED_MAX_DEPTH
  1451	    if isinstance(value, str):
  1452	        return scrub_transcript_text(value, extra_secrets=extra_secrets)
  1453	    if isinstance(value, bytes):
  1454	        return scrub_transcript_text(
  1455	            value.decode("utf-8", errors="replace"), extra_secrets=extra_secrets
  1456	        )
  1457	    if isinstance(value, (tuple, list, dict)):
  1458	        active_seen = seen if seen is not None else set()
  1459	        obj_id = id(value)
  1460	        if obj_id in active_seen:
  1461	            return _REDACTED_CYCLE
  1462	        active_seen.add(obj_id)
  1463	        try:
  1464	            if isinstance(value, (tuple, list)):
  1465	                return [
  1466	                    _scrub_recursive(
  1467	                        item,
  1468	                        extra_secrets,
  1469	                        depth=depth + 1,
  1470	                        max_depth=max_depth,
  1471	                        seen=active_seen,
  1472	                    )
  1473	                    for item in value
  1474	                ]
  1475	            return _scrub_dict(
  1476	                value,
  1477	                extra_secrets,
  1478	                depth=depth + 1,
  1479	                max_depth=max_depth,
  1480	                seen=active_seen,
  1481	            )
  1482	        finally:
  1483	            active_seen.discard(obj_id)
  1484	    return scrub_transcript_text(str(value), extra_secrets=extra_secrets)
```

## 2. ReDoS-Bounded Regex Patterns (Possessive Quantifiers): `kanban/security/scrubber.py:81-86, 753-755, 804-808`

```python
    81	_RE_CONNECTION_URI_PASSWORD: Final[re.Pattern[str]] = re.compile(
    82	    r"""(?i)\b([a-zA-Z][a-zA-Z0-9+.-]++://[^:\s@"',;}\])]*+:)"""
    83	    r"""((?:[^/\s"',;}\])]|/(?!/))++)@"""
    84	    r"""((?:localhost|[a-zA-Z0-9_-]++(?:\.[a-zA-Z0-9_-]++)*+|\d{1,3}(?:\.\d{1,3}){3})"""
    85	    r"""(?::\d++)?(?![a-zA-Z0-9_.@-]|://)(?:/[^\s"',;}\])]*)?)"""
    86	)
```

```python
   753	_RE_COOKIE_HEADER: Final[re.Pattern[str]] = re.compile(
   754	    r"(?im)^([ \t]*+(?:Set-Cookie|Cookie)[ \t]*+:[ \t]*+)([^\r\n]+)$"
   755	)
```

```python
   804	_RE_SIGNED_URL_SECRET: Final[re.Pattern[str]] = re.compile(
   805	    r"(?i)([?&](?:X-Amz-Signature|X-Amz-Security-Token|X-Amz-Credential|"
   806	    r"X-Goog-Signature|sig|signature|token|access_token|secret|api_key|apikey|"
   807	    r"key|password|passwd|auth)=)([^&#\s\"'`<>]++)"
   808	)
```

## 3. `tree_service.py` Push-Protection Enforcement & Label Resolution: `kanban/issues/tree_service.py:99, 136, 258-265, 401`

Note: `tree_service.py` enforces `enforce_secret_push_protection` post-normalization on all three free-text fields (`summary`, `description_markdown`, and free-text `assignees`). Labels are resolved strictly against existing `ProjectLabel` rows in the database (no arbitrary free-text label creation path exists in `tree_service.py`).

```python
    99	    enforce_secret_push_protection(cleaned, field="summary")
   100	    return cleaned
```

```python
   136	    enforce_secret_push_protection(normalized, field="description_markdown")
   137	    return normalized
```

```python
   258	def _resolve_single_label(
   259	    item: str | uuid.UUID,
   260	    labels_by_name: dict[str, ProjectLabel],
   261	    labels_by_id: dict[uuid.UUID, ProjectLabel],
   262	) -> ProjectLabel:
   263	    """Resolve a single label reference by UUID or name."""
   264	    if isinstance(item, uuid.UUID):
   265	        if item in labels_by_id:
```

```python
   401	            enforce_secret_push_protection(ft_clean, field="assignees")
   402	            resolved_free_text.append(ft_clean)
```

## 4. `workpad_service.py` Pre-Lock Push-Protection Enforcement: `kanban/issues/workpad_service.py:141-154`

```python
   141	    enforce_secret_push_protection(normalized, field="body_markdown")
   142	
   143	    now = datetime.now(UTC)
   144	
   145	    # Query existing workpad with row lock
   146	    stmt = (
   147	        select(IssueWorkpad)
   148	        .where(
   149	            IssueWorkpad.issue_id == issue.id,
   150	            IssueWorkpad.principal_id == caller.principal_id,
   151	        )
   152	        .with_for_update()
   153	    )
   154	    existing = (await session.execute(stmt)).scalar_one_or_none()
```
