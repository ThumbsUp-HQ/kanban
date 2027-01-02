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
File: `kanban/services/public_share_service.py:224-242` (total file lines: 4274)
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

## 2b. `_attr_value_has_attachment_uri` (incl. `srcset`, `imagesrcset`, `data-srcset`), `_html_tag_has_attachment_uri`, and `_strip_attachment_attrs_from_tag`
File: `kanban/services/public_share_service.py:767-816` (total file lines: 4274)
```python
767: def _attr_value_has_attachment_uri(attr_name: str, attr_val: str) -> bool:
768:     """Return True if a single HTML attribute value references a URI-02 attachment."""
769:     if attr_name in _ATTACHMENT_URL_ATTRS:
770:         return _is_attachment_uri(attr_val)
771:     if attr_name in {"srcset", "imagesrcset", "data-srcset"}:
772:         for entry in attr_val.split(","):
773:             parts = entry.strip().split()
774:             if parts and _is_attachment_uri(parts[0]):
775:                 return True
776:         return False
777:     if attr_name == "style":
778:         return _style_attr_has_attachment_uri(attr_val)
779:     return False
780: 
781: 
782: def _html_tag_has_attachment_uri(attrs_text: str) -> bool:
783:     """Return True if an HTML tag's URL/srcset/style attributes reference an attachment."""
784:     for match in _RE_HTML_ATTR.finditer(attrs_text):
785:         attr_name = match.group(1).lower()
786:         attr_val = (
787:             match.group(2)
788:             if match.group(2) is not None
789:             else (match.group(3) if match.group(3) is not None else (match.group(4) or ""))
790:         )
791:         if _attr_value_has_attachment_uri(attr_name, attr_val):
792:             return True
793:     return False
794: 
795: 
796: def _strip_attachment_attrs_from_tag(tag_name: str, attrs_text: str) -> str:
797:     """Remove only offending URL/srcset/style attributes from a non-media HTML tag."""
798:     pieces: list[str] = []
799:     pos = 0
800:     for match in _RE_HTML_ATTR.finditer(attrs_text):
801:         attr_name = match.group(1).lower()
802:         attr_val = (
803:             match.group(2)
804:             if match.group(2) is not None
805:             else (match.group(3) if match.group(3) is not None else (match.group(4) or ""))
806:         )
807:         if _attr_value_has_attachment_uri(attr_name, attr_val):
808:             pieces.append(attrs_text[pos : match.start()])
809:             pos = match.end()
810:     pieces.append(attrs_text[pos:])
811:     cleaned_attrs = "".join(pieces).strip()
812:     if cleaned_attrs:
813:         return f"<{tag_name} {cleaned_attrs}>"
814:     return f"<{tag_name}>"
815: 
816: 
```

## 2c. `invalidate_public_analytics_cache` Definition
File: `kanban/services/public_share_service.py:329-360` (total file lines: 4274)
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
File: `kanban/services/public_share_service.py:1650-1660` (total file lines: 4274)
```python
1650:             "shared_views": new_views,
1651:             "metadata_policy": row.metadata_policy_json,
1652:         },
1653:     )
1654:     invalidate_public_analytics_cache(
1655:         workspace_id=project.workspace_id,
1656:         project_id=project.id,
1657:         share_id=row.id,
1658:     )
1659: 
1660:     return _serialize_admin_share(row, kek=kek, base_url=base_url)
```

## 2e. `invalidate_public_analytics_cache` Call Site: `rotate_project_public_share`
File: `kanban/services/public_share_service.py:1722-1732` (total file lines: 4274)
```python
1722:             "name": row.name,
1723:         },
1724:     )
1725:     invalidate_public_analytics_cache(
1726:         workspace_id=project.workspace_id,
1727:         project_id=project.id,
1728:         share_id=row.id,
1729:     )
1730: 
1731:     return _serialize_admin_share(row, kek=kek, base_url=base_url, known_token=new_token)
1732: 
```

## 2f. `invalidate_public_analytics_cache` Call Site: `revoke_project_public_share`
File: `kanban/services/public_share_service.py:1773-1783` (total file lines: 4274)
```python
1773:                 "name": row.name,
1774:             },
1775:         )
1776:         invalidate_public_analytics_cache(
1777:             workspace_id=project.workspace_id,
1778:             project_id=project.id,
1779:             share_id=row.id,
1780:         )
1781: 
1782:     return _serialize_admin_share(row, kek=None, base_url="")
1783: 
```

## 2g. `invalidate_public_analytics_cache` Call Site: `revoke_all_project_public_shares`
File: `kanban/services/public_share_service.py:1828-1838` (total file lines: 4274)
```python
1828:                     "bulk_revoke": True,
1829:                 },
1830:             )
1831:         invalidate_public_analytics_cache(
1832:             workspace_id=project.workspace_id,
1833:             project_id=project.id,
1834:         )
1835: 
1836:     return PublicShareRevokeAllResponse(revoked_count=len(rows))
1837: 
1838: 
```

## 2h. `_ALLOWED_PUBLIC_VIEW_VISIBILITIES` Definition
File: `kanban/services/public_share_service.py:3280-3283` (total file lines: 4274)
```python
3280: _ALLOWED_PUBLIC_VIEW_VISIBILITIES: Final[tuple[str, ...]] = ("project",)
3281: _ALLOWED_PUBLIC_STATE_GROUPS: Final[frozenset[PublicShareStateGroup]] = frozenset(
3282:     {"backlog", "unstarted", "started", "completed", "cancelled"}
3283: )
```

## 2i. `list_public_views` Query Enforcing Same-Project and `visibility IN ('project')`
File: `kanban/services/public_share_service.py:3470-3488` (total file lines: 4274)
```python
3470:     view_rows = list(
3471:         (
3472:             await bundle.session.execute(
3473:                 select(View)
3474:                 .join(ObjectRecord, ObjectRecord.id == View.id)
3475:                 .where(
3476:                     View.workspace_id == bundle.share.workspace_id,
3477:                     View.project_id == bundle.project.id,
3478:                     ObjectRecord.project_id == bundle.project.id,
3479:                     View.visibility.in_(_ALLOWED_PUBLIC_VIEW_VISIBILITIES),
3480:                     ObjectRecord.deleted_at.is_(None),
3481:                     ObjectRecord.archived_at.is_(None),
3482:                 )
3483:                 .order_by(View.sort_rank.asc(), View.name.asc(), View.id.asc())
3484:                 .limit(limit)
3485:                 .offset(offset)
3486:             )
3487:         )
3488:         .scalars()
```

## 3a. Attachment Stripping Vectors (`srcset`, `imagesrcset`, `data-srcset`, dot-segments, Markdown ref defs)
File: `kanban/tests/services/test_public_share_sanitization.py:440-468` (total file lines: 954)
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
453:         (
454:             '<link rel="preload" as="image" '
455:             f'imagesrcset="https://safe.example/a.png 200w, /api/v1/attachments/{att} 400w">'
456:         ),
457:         f'<div data-srcset="/api/v1/attachments/{att} 1x, https://safe.example/b.png 2x">Hi</div>',
458:         f'<a href="https://k.example.com/api/v1/attachments/{att}">Click</a>',
459:         f'<table background="/api/v1/attachments/{att}"><tr><td>Cell</td></tr></table>',
460:         f"<div style=\"background-image: url('/api/v1/./attachments/{att}')\">Hi</div>",
461:         f'<div style="background:url(&#x2f;api&#x2f;v1&#x2f;attachments&#x2f;{att})">Hi2</div>',
462:         f'<button formaction="attachment://att_{att}">Go</button>',
463:         f'<svg><use xlink:href="/api/v1/attachments/{att}"/></svg>',
464:         f"Bare https://k.example.com/api/v1/attachments/%61tt_{att}",
465:         f"Bare //k.example.com/api/v1/./attachments/{att}",
466:         f"Bare attachment%3a%2f%2fatt_{att}",
467:         f"Bare &#x61;ttachment://att_{att}",
468:         f"Bare &#0000097;ttachment://att_{att}",
```

## 3b. Cross-Tenant & Policy-Hash Analytics Cache Non-Collision
File: `kanban/tests/services/test_public_share_sanitization.py:570-590` (total file lines: 954)
```python
570:     quiet_key_pol_b = (ws_quiet, proj_q, share_q, h_b, (90, 14, 20, 100, 1))
571:     svc._PUBLIC_ANALYTICS_CACHE[quiet_key] = (9e18, dummy_resp)  # noqa: SLF001
572:     # Same (workspace_id, project_id, share_id, query_params) with a different policy_hash
573:     # MUST occupy a distinct cache slot so policy changes never serve stale responses.
574:     assert quiet_key != quiet_key_pol_b
575:     assert quiet_key_pol_b not in svc._PUBLIC_ANALYTICS_CACHE  # noqa: SLF001
576:     pol_b_resp = dummy_resp.model_copy(update={"window_days": 30})
577:     svc._PUBLIC_ANALYTICS_CACHE[quiet_key_pol_b] = (9e18, pol_b_resp)  # noqa: SLF001
578:     assert svc._PUBLIC_ANALYTICS_CACHE[quiet_key][1].window_days == 90  # noqa: SLF001
579:     assert svc._PUBLIC_ANALYTICS_CACHE[quiet_key_pol_b][1].window_days == 30  # noqa: SLF001
580: 
581:     # Noisy tenant inserts far more than per-workspace cap
582:     for seed in range(svc.PUBLIC_SHARE_ANALYTICS_CACHE_MAX_ENTRIES_PER_WORKSPACE + 40):
583:         svc._evict_public_analytics_cache_for_insert(ws_noisy)  # noqa: SLF001
584:         noisy_key = (ws_noisy, proj_n, share_n, h_a, (90, 14, 20, 100, seed))
585:         svc._PUBLIC_ANALYTICS_CACHE[noisy_key] = (9e18, dummy_resp)  # noqa: SLF001
586: 
587:     # Quiet tenant entry MUST survive intact while noisy tenant is capped
588:     assert quiet_key in svc._PUBLIC_ANALYTICS_CACHE  # noqa: SLF001
589:     noisy_entries = [
590:         k
```

## 3c. Aggregate UTF-8 Byte Cap & Private/Workspace/Cross-Project Saved View Exclusion
File: `kanban/tests/services/test_public_share_sanitization.py:895-916` (total file lines: 954)
```python
895:     assert 0 < len(cfs) < 5
896:     assert total_bytes <= MAX_PUBLIC_ISSUE_CUSTOM_FIELDS_BYTES
897: 
898:     # 2. Verify saved views exclude private, workspace, cross-project views and filter UUIDs
899:     r_views = await api_env.client.get(f"/api/v1/public/shares/{token}/views")
900:     assert r_views.status_code == 200, r_views.text
901:     views_data = r_views.json()["items"]
902:     assert [v["name"] for v in views_data] == ["Public View A"]
903:     assert "Private View A" not in r_views.text
904:     assert "Workspace View A" not in r_views.text
905:     assert "Cross Project View B" not in r_views.text
906:     assert str(view_priv) not in r_views.text
907:     assert str(view_ws) not in r_views.text
908:     assert str(view_cross_proj) not in r_views.text
909:     flt = views_data[0]["filters"]
910:     assert flt["state_ids"] == [str(state_a)]
911:     assert flt["priority_ids"] == [str(prio_a)]
912:     assert str(state_b) not in r_views.text
913:     assert str(prio_b) not in r_views.text
914:     assert flt["label_ids"] == []
915:     assert flt["cycle_ids"] == []
916:     assert flt["module_ids"] == []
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
