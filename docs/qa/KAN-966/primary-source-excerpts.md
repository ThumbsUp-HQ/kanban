# KAN-966 Primary Source Excerpts (Generated Programmatically)

Every snippet below is extracted verbatim from disk with exact 1-indexed line numbers.

## 1. All Route Handlers in `kanban/api/v1/public_shares.py` (AST Return Annotations)
File: `kanban/api/v1/public_shares.py` (total file lines: 924)

| Handler Function | Lines | Return Annotation | Decorator Path |
| :--- | :--- | :--- | :--- |
| `list_public_shares` | `:337-359` | `PublicShareAdminListResponse` | `GET ''` |
| `create_public_share` | `:368-388` | `PublicShareAdminResponse` | `POST ''` |
| `revoke_all_public_shares` | `:396-405` | `PublicShareRevokeAllResponse` | `POST '/revoke-all'` |
| `get_public_share` | `:413-431` | `PublicShareAdminResponse` | `GET '/{share_id}'` |
| `update_public_share` | `:439-461` | `PublicShareAdminResponse` | `PATCH '/{share_id}'` |
| `rotate_public_share` | `:469-489` | `PublicShareAdminResponse` | `POST '/{share_id}/rotate'` |
| `revoke_public_share` | `:497-507` | `PublicShareAdminResponse` | `POST '/{share_id}/revoke'` |
| `get_public_share_manifest` | `:520-529` | `PublicShareManifestResponse` | `GET ''` |
| `list_public_share_issues` | `:537-573` | `PublicShareIssueListResponse` | `GET '/issues'` |
| `get_public_share_issue` | `:581-591` | `PublicShareIssueSummary` | `GET '/issues/{issue_key}'` |
| `list_public_share_issue_comments` | `:599-618` | `PublicShareCommentListResponse` | `GET '/issues/{issue_key}/comments'` |
| `list_public_share_issue_history` | `:626-645` | `PublicShareHistoryListResponse` | `GET '/issues/{issue_key}/history'` |
| `list_public_share_cycles` | `:653-666` | `PublicShareCycleListResponse` | `GET '/cycles'` |
| `list_public_share_modules` | `:674-687` | `PublicShareModuleListResponse` | `GET '/modules'` |
| `list_public_share_docs` | `:695-708` | `PublicShareDocListResponse` | `GET '/docs'` |
| `list_public_share_stickies` | `:716-729` | `PublicShareStickyListResponse` | `GET '/stickies'` |
| `get_public_share_analytics` | `:738-765` | `PublicShareAnalyticsResponse` | `GET '/analytics'` |
| `list_public_share_views` | `:773-786` | `PublicShareSavedViewListResponse` | `GET '/views'` |
| `get_public_share_attachment` | `:835-876` | `Response` | `GET '/attachments/{attachment_id}'` |
| `get_public_share_icon` | `:883-919` | `Response` | `GET '/icon'` |

Zero route handlers return raw dicts or `avatar_url`; every public share route returns a strict `ConfigDict(extra='forbid')` Pydantic DTO or bounded binary `Response`.

## 2a. `_ATTACHMENT_URL_ATTRS` and `_MEDIA_ATTACHMENT_TAGS`
File: `kanban/services/public_share_service.py:224-242` (total file lines: 4281)
```python
224: # Inline attachment stripping regexes when show_attachments=False
225: _ATTACHMENT_URL_ATTRS: Final[frozenset[str]] = frozenset(
226:     {"src", "href", "poster", "data", "data-src", "xlink:href", "background", "formaction"}
227: )
228: _MEDIA_ATTACHMENT_TAGS: Final[frozenset[str]] = frozenset(
229:     {
230:         "img",
231:         "source",
232:         "video",
233:         "audio",
234:         "iframe",
235:         "embed",
236:         "track",
237:         "object",
238:         "area",
239:         "link",
240:         "image",
241:         "use",
242:         "feimage",
```

## 2b. `_attr_value_has_attachment_uri` (bounded HTML-entity unescape + `srcset`/`imagesrcset`/`data-srcset`), `_html_tag_has_attachment_uri`, and `_strip_attachment_attrs_from_tag`
File: `kanban/services/public_share_service.py:767-823` (total file lines: 4281)
```python
767: def _attr_value_has_attachment_uri(attr_name: str, attr_val: str) -> bool:
768:     """Return True if a single HTML attribute value references a URI-02 attachment."""
769:     if attr_name in _ATTACHMENT_URL_ATTRS:
770:         return _is_attachment_uri(attr_val)
771:     if attr_name in {"srcset", "imagesrcset", "data-srcset"}:
772:         # Bounded HTML-entity unescape (no percent-decoding before comma split so %2C stays intact).
773:         decoded_srcset = attr_val
774:         for _ in range(_MAX_HTML_UNESCAPE_PASSES):
775:             nxt = html.unescape(decoded_srcset)
776:             if nxt == decoded_srcset:
777:                 break
778:             decoded_srcset = nxt
779:         for entry in decoded_srcset.split(","):
780:             parts = entry.strip().split()
781:             if parts and _is_attachment_uri(parts[0]):
782:                 return True
783:         return False
784:     if attr_name == "style":
785:         return _style_attr_has_attachment_uri(attr_val)
786:     return False
787: 
788: 
789: def _html_tag_has_attachment_uri(attrs_text: str) -> bool:
790:     """Return True if an HTML tag's URL/srcset/style attributes reference an attachment."""
791:     for match in _RE_HTML_ATTR.finditer(attrs_text):
792:         attr_name = match.group(1).lower()
793:         attr_val = (
794:             match.group(2)
795:             if match.group(2) is not None
796:             else (match.group(3) if match.group(3) is not None else (match.group(4) or ""))
797:         )
798:         if _attr_value_has_attachment_uri(attr_name, attr_val):
799:             return True
800:     return False
801: 
802: 
803: def _strip_attachment_attrs_from_tag(tag_name: str, attrs_text: str) -> str:
804:     """Remove only offending URL/srcset/style attributes from a non-media HTML tag."""
805:     pieces: list[str] = []
806:     pos = 0
807:     for match in _RE_HTML_ATTR.finditer(attrs_text):
808:         attr_name = match.group(1).lower()
809:         attr_val = (
810:             match.group(2)
811:             if match.group(2) is not None
812:             else (match.group(3) if match.group(3) is not None else (match.group(4) or ""))
813:         )
814:         if _attr_value_has_attachment_uri(attr_name, attr_val):
815:             pieces.append(attrs_text[pos : match.start()])
816:             pos = match.end()
817:     pieces.append(attrs_text[pos:])
818:     cleaned_attrs = "".join(pieces).strip()
819:     if cleaned_attrs:
820:         return f"<{tag_name} {cleaned_attrs}>"
821:     return f"<{tag_name}>"
822: 
823: 
```

## 2c. `invalidate_public_analytics_cache` Definition
File: `kanban/services/public_share_service.py:329-360` (total file lines: 4281)
```python
329: def invalidate_public_analytics_cache(
330:     *,
331:     workspace_id: uuid.UUID | None = None,
332:     project_id: uuid.UUID | None = None,
333:     share_id: uuid.UUID | None = None,
334: ) -> int:
335:     """Remove cached public analytics entries matching the supplied tenant/share scope."""
336:     if workspace_id is None and project_id is None and share_id is None:
337:         count = len(_PUBLIC_ANALYTICS_CACHE)
338:         _PUBLIC_ANALYTICS_CACHE.clear()
339:         return count
340:     to_drop: list[tuple[Any, ...]] = []
341:     for key in _PUBLIC_ANALYTICS_CACHE:
342:         if len(key) < 3:  # noqa: PLR2004
343:             continue
344:         if workspace_id is not None and key[0] != workspace_id:
345:             continue
346:         if project_id is not None and key[1] != project_id:
347:             continue
348:         if share_id is not None and key[2] != share_id:
349:             continue
350:         to_drop.append(key)
351:     for key in to_drop:
352:         _PUBLIC_ANALYTICS_CACHE.pop(key, None)
353:     return len(to_drop)
354: 
355: 
356: def clear_public_analytics_cache() -> None:
357:     """Clear the short-lived server-side public analytics response cache."""
358:     invalidate_public_analytics_cache()
359: 
360: 
```

## 2d. `invalidate_public_analytics_cache` Call Site: `update_project_public_share`
File: `kanban/services/public_share_service.py:1657-1667` (total file lines: 4281)
```python
1657:             "shared_views": new_views,
1658:             "metadata_policy": row.metadata_policy_json,
1659:         },
1660:     )
1661:     invalidate_public_analytics_cache(
1662:         workspace_id=project.workspace_id,
1663:         project_id=project.id,
1664:         share_id=row.id,
1665:     )
1666: 
1667:     return _serialize_admin_share(row, kek=kek, base_url=base_url)
```

## 2e. `invalidate_public_analytics_cache` Call Site: `rotate_project_public_share`
File: `kanban/services/public_share_service.py:1729-1739` (total file lines: 4281)
```python
1729:             "name": row.name,
1730:         },
1731:     )
1732:     invalidate_public_analytics_cache(
1733:         workspace_id=project.workspace_id,
1734:         project_id=project.id,
1735:         share_id=row.id,
1736:     )
1737: 
1738:     return _serialize_admin_share(row, kek=kek, base_url=base_url, known_token=new_token)
1739: 
```

## 2f. `invalidate_public_analytics_cache` Call Site: `revoke_project_public_share`
File: `kanban/services/public_share_service.py:1780-1790` (total file lines: 4281)
```python
1780:                 "name": row.name,
1781:             },
1782:         )
1783:         invalidate_public_analytics_cache(
1784:             workspace_id=project.workspace_id,
1785:             project_id=project.id,
1786:             share_id=row.id,
1787:         )
1788: 
1789:     return _serialize_admin_share(row, kek=None, base_url="")
1790: 
```

## 2g. `invalidate_public_analytics_cache` Call Site: `revoke_all_project_public_shares`
File: `kanban/services/public_share_service.py:1835-1845` (total file lines: 4281)
```python
1835:                     "bulk_revoke": True,
1836:                 },
1837:             )
1838:         invalidate_public_analytics_cache(
1839:             workspace_id=project.workspace_id,
1840:             project_id=project.id,
1841:         )
1842: 
1843:     return PublicShareRevokeAllResponse(revoked_count=len(rows))
1844: 
1845: 
```

## 2h. `_ALLOWED_PUBLIC_VIEW_VISIBILITIES` Definition
File: `kanban/services/public_share_service.py:3287-3290` (total file lines: 4281)
```python
3287: _ALLOWED_PUBLIC_VIEW_VISIBILITIES: Final[tuple[str, ...]] = ("project",)
3288: _ALLOWED_PUBLIC_STATE_GROUPS: Final[frozenset[PublicShareStateGroup]] = frozenset(
3289:     {"backlog", "unstarted", "started", "completed", "cancelled"}
3290: )
```

## 2i. `list_public_views` Query Enforcing Same-Project and `visibility IN ('project')`
File: `kanban/services/public_share_service.py:3477-3495` (total file lines: 4281)
```python
3477:     view_rows = list(
3478:         (
3479:             await bundle.session.execute(
3480:                 select(View)
3481:                 .join(ObjectRecord, ObjectRecord.id == View.id)
3482:                 .where(
3483:                     View.workspace_id == bundle.share.workspace_id,
3484:                     View.project_id == bundle.project.id,
3485:                     ObjectRecord.project_id == bundle.project.id,
3486:                     View.visibility.in_(_ALLOWED_PUBLIC_VIEW_VISIBILITIES),
3487:                     ObjectRecord.deleted_at.is_(None),
3488:                     ObjectRecord.archived_at.is_(None),
3489:                 )
3490:                 .order_by(View.sort_rank.asc(), View.name.asc(), View.id.asc())
3491:                 .limit(limit)
3492:                 .offset(offset)
3493:             )
3494:         )
3495:         .scalars()
```

## 3a. Attachment Stripping Vectors (`&#x20;`, `&#44`, `&amp;#44;`, `SRCSET`, `IMAGESRCSET`, `DATA-SRCSET`, unquoted, dot-segments, Markdown ref defs)
File: `kanban/tests/services/test_public_share_sanitization.py:440-475` (total file lines: 966)
```python
440:         f"[angle](<attachment://att_{att}>)",
441:         f'[abs-angle](<https://k.example.com/api/v1/./attachments/{att}> "t")',
442:         f"[dotseg](/api/v1/foo/.././attachments/{att}?dl=1#x)",
443:         f"[proto](//cdn.example.com/api/v1/attachments/{att})",
444:         f"[ref-link][r1]\n\n[r1]: attachment://att_{att}",
445:         f"![ref-img][r2]\n\n[r2]: </api/v1/./attachments/{att}>",
446:         f"[ref-abs][r3]\n\n[r3]: https://k.example.com/api/v1/attachments/{att}",
447:         f"Auto <attachment://att_{att}> end",
448:         f"Auto <https://k.example.com/api/v1/./attachments/{att}> end",
449:         f"Auto </api/v1/attachments/{att}> end",
450:         f"Enc <&#97;ttachment://att_{att}> end",
451:         f'<img src="attachment://att_{att}" alt="x">',
452:         f'<img srcset="https://safe.example/a.png 1x, /api/v1/./attachments/{att} 2x">',
453:         f'<img srcset="/api/v1/attachments/{att}&#x20;2x">',
454:         f'<img srcset="https://safe.example/a.png 1x&#44/api/v1/attachments/{att} 2x">',
455:         f'<img srcset="https://safe.example/a.png 1x&amp;#44;/api/v1/attachments/{att} 2x">',
456:         f'<IMG SRCSET="/api/v1/attachments/{att} 1x">',
457:         f'<LINK IMAGESRCSET="/api/v1/attachments/{att} 200w">',
458:         f'<DIV DATA-SRCSET="/api/v1/attachments/{att} 2x">Hi</DIV>',
459:         f"<div data-srcset=/api/v1/attachments/{att}>Hi</div>",
460:         (
461:             '<link rel="preload" as="image" '
462:             f'imagesrcset="https://safe.example/a.png 200w, /api/v1/attachments/{att} 400w">'
463:         ),
464:         f'<div data-srcset="/api/v1/attachments/{att} 1x, https://safe.example/b.png 2x">Hi</div>',
465:         f'<a href="https://k.example.com/api/v1/attachments/{att}">Click</a>',
466:         f'<table background="/api/v1/attachments/{att}"><tr><td>Cell</td></tr></table>',
467:         f"<div style=\"background-image: url('/api/v1/./attachments/{att}')\">Hi</div>",
468:         f'<div style="background:url(&#x2f;api&#x2f;v1&#x2f;attachments&#x2f;{att})">Hi2</div>',
469:         f'<button formaction="attachment://att_{att}">Go</button>',
470:         f'<svg><use xlink:href="/api/v1/attachments/{att}"/></svg>',
471:         f"Bare https://k.example.com/api/v1/attachments/%61tt_{att}",
472:         f"Bare //k.example.com/api/v1/./attachments/{att}",
473:         f"Bare attachment%3a%2f%2fatt_{att}",
474:         f"Bare &#x61;ttachment://att_{att}",
475:         f"Bare &#0000097;ttachment://att_{att}",
```

## 3b. Explicit `data-srcset` `<div>` Survival Assertion
File: `kanban/tests/services/test_public_share_sanitization.py:506-517` (total file lines: 966)
```python
506:         f'<div style="background: url(\\/api\\/v1\\/attachments\\/{att})">CssEsc</div>'
507:     )
508:     assert "ImgSet" in svc.strip_inline_attachments(
509:         f"<div style=\"background-image: image-set('/api/v1/attachments/{att}' 1x)\">ImgSet</div>"
510:     )
511:     stripped_div = svc.strip_inline_attachments(
512:         f'<div data-srcset="/api/v1/attachments/{att} 1x, https://safe.example/b.png 2x">keep</div>'
513:     )
514:     assert stripped_div == "<div>keep</div>"
515:     assert str(att) not in stripped_div
516: 
517: 
```

## 3c. Cross-Tenant & Policy-Hash Analytics Cache Non-Collision
File: `kanban/tests/services/test_public_share_sanitization.py:580-602` (total file lines: 966)
```python
580: 
581:     quiet_key = (ws_quiet, proj_q, share_q, h_a, (90, 14, 20, 100, 1))
582:     quiet_key_pol_b = (ws_quiet, proj_q, share_q, h_b, (90, 14, 20, 100, 1))
583:     svc._PUBLIC_ANALYTICS_CACHE[quiet_key] = (9e18, dummy_resp)  # noqa: SLF001
584:     # Same (workspace_id, project_id, share_id, query_params) with a different policy_hash
585:     # MUST occupy a distinct cache slot so policy changes never serve stale responses.
586:     assert quiet_key != quiet_key_pol_b
587:     assert quiet_key_pol_b not in svc._PUBLIC_ANALYTICS_CACHE  # noqa: SLF001
588:     pol_b_resp = dummy_resp.model_copy(update={"window_days": 30})
589:     svc._PUBLIC_ANALYTICS_CACHE[quiet_key_pol_b] = (9e18, pol_b_resp)  # noqa: SLF001
590:     assert svc._PUBLIC_ANALYTICS_CACHE[quiet_key][1].window_days == 90  # noqa: SLF001
591:     assert svc._PUBLIC_ANALYTICS_CACHE[quiet_key_pol_b][1].window_days == 30  # noqa: SLF001
592: 
593:     # Noisy tenant inserts far more than per-workspace cap
594:     for seed in range(svc.PUBLIC_SHARE_ANALYTICS_CACHE_MAX_ENTRIES_PER_WORKSPACE + 40):
595:         svc._evict_public_analytics_cache_for_insert(ws_noisy)  # noqa: SLF001
596:         noisy_key = (ws_noisy, proj_n, share_n, h_a, (90, 14, 20, 100, seed))
597:         svc._PUBLIC_ANALYTICS_CACHE[noisy_key] = (9e18, dummy_resp)  # noqa: SLF001
598: 
599:     # Quiet tenant entry MUST survive intact while noisy tenant is capped
600:     assert quiet_key in svc._PUBLIC_ANALYTICS_CACHE  # noqa: SLF001
601:     noisy_entries = [
602:         k
```

## 3d. Aggregate UTF-8 Byte Cap & Private/Workspace/Cross-Project Saved View Exclusion
File: `kanban/tests/services/test_public_share_sanitization.py:905-930` (total file lines: 966)
```python
905:         for cf in cfs
906:     )
907:     assert 0 < len(cfs) < 5
908:     assert total_bytes <= MAX_PUBLIC_ISSUE_CUSTOM_FIELDS_BYTES
909: 
910:     # 2. Verify saved views exclude private, workspace, cross-project views and filter UUIDs
911:     r_views = await api_env.client.get(f"/api/v1/public/shares/{token}/views")
912:     assert r_views.status_code == 200, r_views.text
913:     views_data = r_views.json()["items"]
914:     assert [v["name"] for v in views_data] == ["Public View A"]
915:     assert "Private View A" not in r_views.text
916:     assert "Workspace View A" not in r_views.text
917:     assert "Cross Project View B" not in r_views.text
918:     assert str(view_priv) not in r_views.text
919:     assert str(view_ws) not in r_views.text
920:     assert str(view_cross_proj) not in r_views.text
921:     flt = views_data[0]["filters"]
922:     assert flt["state_ids"] == [str(state_a)]
923:     assert flt["priority_ids"] == [str(prio_a)]
924:     assert str(state_b) not in r_views.text
925:     assert str(prio_b) not in r_views.text
926:     assert flt["label_ids"] == []
927:     assert flt["cycle_ids"] == []
928:     assert flt["module_ids"] == []
929:     assert gh_tok not in r_views.text
930:     assert "ops@corp.internal" not in r_views.text
```

## 4. `kanban/tests/contracts/test_storage_and_url_contracts.py` AST Test Function Index
File: `kanban/tests/contracts/test_storage_and_url_contracts.py` (total file lines: 1486)

| Test Function | Line Range |
| :--- | :--- |
| `test_contract_registries_complete_and_zero_tmp_defaults` | `:247-286` |
| `test_kb_data_dir_derivation_and_legacy_alias_precedence` | `:289-409` |
| `test_compose_exporter_dockerfile_and_cutover_runbook_parity` | `:514-616` |
| `test_cascading_contract_annotations_and_docs_invariants` | `:619-687` |
| `test_frozen_hkdf_and_aes_gcm_aad_kat_vectors` | `:690-736` |
| `test_persisted_uri_contracts_and_paste_normalization` | `:739-766` |
| `test_storage_audit_detector_persistent_vs_ephemeral` | `:769-866` |
| `test_system_status_surfaces_ephemeral_warnings_only_to_server_admin` | `:870-895` |
| `test_plane_importer_and_portable_exporter_round_trip_blobs` | `:899-955` |
| `test_scheduled_backup_and_entrypoint_round_trip_attachments_icons_and_keyring` | `:958-1116` |
| `test_storage_contracts_edge_branches_and_module_coverage` | `:1119-1486` |
