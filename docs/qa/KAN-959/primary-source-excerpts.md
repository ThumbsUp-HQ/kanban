# Primary Source Excerpts for KAN-959

Verbatim line-numbered excerpts from `kanban/workflows/attestation_gate.py` (commit base `d20c888318a3493b02ca4ad8314f427ec03caa23`, branch `fix/kan959-r2`).

## `_evaluate_forgejo_response` (`kanban/workflows/attestation_gate.py:L578-L691`)

```python
 578: def _evaluate_forgejo_response(
 579:     data: object,
 580:     clean_sha: str,
 581:     run_id: str,
 582: ) -> CiCheckRunResult:
 583:     """Evaluate Forgejo/Gitea statuses requiring every latest context to succeed for clean_sha."""
 584:     if isinstance(data, list):
 585:         statuses = data
 586:         parent_sha = ""
 587:         details_dict: dict[str, Any] = {"statuses": statuses}
 588:     elif isinstance(data, dict):
 589:         raw_statuses = data.get("statuses", [data])
 590:         statuses = raw_statuses if isinstance(raw_statuses, list) else []
 591:         parent_sha = str(data.get("head_sha") or data.get("sha") or "").strip().lower()
 592:         details_dict = data
 593:     else:
 594:         return CiCheckRunResult(
 595:             verified=False,
 596:             provider="forgejo",
 597:             status="error",
 598:             head_sha=clean_sha,
 599:             run_id=run_id,
 600:             error_code="CI_CHECK_RUN_FAILED",
 601:             error_detail="Invalid Forgejo commit status response payload",
 602:         )
 603: 
 604:     if not statuses:
 605:         return CiCheckRunResult(
 606:             verified=False,
 607:             provider="forgejo",
 608:             status="failure",
 609:             head_sha=clean_sha,
 610:             run_id=run_id,
 611:             conclusion="failure",
 612:             error_code="CI_CHECK_RUN_FAILED",
 613:             error_detail="Forgejo commit status list is empty",
 614:             details=details_dict,
 615:         )
 616: 
 617:     latest_by_context: dict[str, tuple[tuple[float, int], str]] = {}
 618:     for item in statuses:
 619:         if not isinstance(item, dict):
 620:             return CiCheckRunResult(
 621:                 verified=False,
 622:                 provider="forgejo",
 623:                 status="error",
 624:                 head_sha=clean_sha,
 625:                 run_id=run_id,
 626:                 error_code="CI_CHECK_RUN_FAILED",
 627:                 error_detail="Invalid entry in Forgejo commit status list",
 628:                 details=details_dict,
 629:             )
 630:         item_sha = (
 631:             str(
 632:                 item.get("head_sha")
 633:                 or item.get("sha")
 634:                 or item.get("commit_sha")
 635:                 or parent_sha
 636:                 or ""
 637:             )
 638:             .strip()
 639:             .lower()
 640:         )
 641:         if not item_sha or item_sha != clean_sha:
 642:             return CiCheckRunResult(
 643:                 verified=False,
 644:                 provider="forgejo",
 645:                 status="sha_mismatch",
 646:                 head_sha=clean_sha,
 647:                 run_id=run_id,
 648:                 conclusion="failure",
 649:                 error_code="CI_CHECK_RUN_FAILED",
 650:                 error_detail=(
 651:                     f"Forgejo commit status missing or mismatched head_sha for '{clean_sha}'"
 652:                 ),
 653:                 details=details_dict,
 654:             )
 655:         ctx = str(item.get("context") or "").strip()
 656:         state = str(item.get("state") or "").strip().lower()
 657:         sort_key = _parse_forgejo_status_sort_key(item)
 658:         existing = latest_by_context.get(ctx)
 659:         if (
 660:             existing is None
 661:             or sort_key > existing[0]
 662:             or (sort_key == existing[0] and state != "success")
 663:         ):
 664:             latest_by_context[ctx] = (sort_key, state)
 665: 
 666:     for ctx, (_, state) in latest_by_context.items():
 667:         if state != "success":
 668:             ctx_label = ctx or "<default>"
 669:             return CiCheckRunResult(
 670:                 verified=False,
 671:                 provider="forgejo",
 672:                 status=state or "failure",
 673:                 head_sha=clean_sha,
 674:                 run_id=run_id,
 675:                 conclusion=state or "failure",
 676:                 error_code="CI_CHECK_RUN_FAILED",
 677:                 error_detail=(
 678:                     f"Forgejo commit status context '{ctx_label}' is '{state or 'missing'}'"
 679:                 ),
 680:                 details=details_dict,
 681:             )
 682: 
 683:     return CiCheckRunResult(
 684:         verified=True,
 685:         provider="forgejo",
 686:         status="success",
 687:         head_sha=clean_sha,
 688:         run_id=run_id,
 689:         conclusion="success",
 690:         details=details_dict,
 691:     )
```

## `_parse_rekor_integrated_time` (`kanban/workflows/attestation_gate.py:L1219-L1236`)

```python
1219: def _parse_rekor_integrated_time(raw_ts: object) -> dt.datetime | None:
1220:     """Strictly parse a POSIX epoch timestamp using ASCII digits and safe datetime bounds."""
1221:     if isinstance(raw_ts, bool):
1222:         return None
1223:     if isinstance(raw_ts, str):
1224:         if not raw_ts or not raw_ts.isascii() or not raw_ts.isdigit():
1225:             return None
1226:         epoch = int(raw_ts)
1227:     elif isinstance(raw_ts, int):
1228:         epoch = raw_ts
1229:     else:
1230:         return None
1231:     if epoch < 0 or epoch > _MAX_EPOCH_SECONDS:
1232:         return None
1233:     try:
1234:         return dt.datetime.fromtimestamp(epoch, tz=dt.UTC)
1235:     except (ValueError, OverflowError, OSError):
1236:         return None
```

## `_resolve_bundle_check_time` (`kanban/workflows/attestation_gate.py:L1239-L1251`)

```python
1239: def _resolve_bundle_check_time(
1240:     verification_material: dict[str, Any] | None,
1241:     *,
1242:     rekor_proof_verified: bool = False,
1243: ) -> dt.datetime:
1244:     """Return current UTC time unless a cryptographically verified Rekor proof supplies time."""
1245:     if rekor_proof_verified and verification_material:
1246:         entries = verification_material.get("tlogEntries")
1247:         if isinstance(entries, list) and entries and isinstance(entries[0], dict):
1248:             parsed_ts = _parse_rekor_integrated_time(entries[0].get("integratedTime"))
1249:             if parsed_ts is not None:
1250:                 return parsed_ts
1251:     return dt.datetime.now(dt.UTC)
```

## `_matches_oidc_identities` (`kanban/workflows/attestation_gate.py:L1254-L1272`)

```python
1254: def _matches_oidc_identities(
1255:     leaf: x509.Certificate,
1256:     oidc_rules: list[dict[str, str]],
1257: ) -> bool:
1258:     """Return True strictly if leaf matches both non-empty issuer and subject of an OIDC rule."""
1259:     if not oidc_rules:
1260:         return False
1261:     cert_issuer = _extract_fulcio_issuer(leaf)
1262:     cert_subjects = _extract_cert_san_subjects(leaf)
1263:     if not cert_issuer or not cert_subjects:
1264:         return False
1265:     for rule in oidc_rules:
1266:         exp_issuer = str(rule.get("issuer") or "").strip()
1267:         exp_subject = str(rule.get("subject") or "").strip()
1268:         if not exp_issuer or not exp_subject:
1269:             continue
1270:         if cert_issuer == exp_issuer and exp_subject in cert_subjects:
1271:             return True
1272:     return False
```

## `_validate_in_toto_statement` (`kanban/workflows/attestation_gate.py:L1451-L1529`)

```python
1451: def _validate_in_toto_statement(
1452:     statement: dict[str, Any],
1453:     clean_sha: str,
1454: ) -> SlsaProvenanceResult:
1455:     """Validate in-toto v1 SLSA provenance fields and subject digest match against clean_sha."""
1456:     stmt_type = statement.get("_type")
1457:     if stmt_type != "https://in-toto.io/Statement/v1":
1458:         return SlsaProvenanceResult(
1459:             verified=False,
1460:             error_code="SLSA_STATEMENT_INVALID",
1461:             error_detail=(
1462:                 f"Statement _type must be 'https://in-toto.io/Statement/v1', got '{stmt_type}'"
1463:             ),
1464:         )
1465: 
1466:     pred_type = statement.get("predicateType")
1467:     if pred_type not in (
1468:         "https://slsa.dev/provenance/v1",
1469:         "https://slsa.dev/provenance/v0.2",
1470:     ):
1471:         return SlsaProvenanceResult(
1472:             verified=False,
1473:             error_code="SLSA_STATEMENT_INVALID",
1474:             error_detail=f"Unsupported predicateType '{pred_type}'",
1475:         )
1476: 
1477:     subjects = statement.get("subject", [])
1478:     if not isinstance(subjects, list) or not subjects:
1479:         return SlsaProvenanceResult(
1480:             verified=False,
1481:             error_code="SLSA_STATEMENT_INVALID",
1482:             error_detail="Statement subject array is missing or empty",
1483:         )
1484: 
1485:     matched_subject, all_digests = _find_matching_subject(subjects, clean_sha)
1486:     if matched_subject is None:
1487:         return SlsaProvenanceResult(
1488:             verified=False,
1489:             error_code="SLSA_DIGEST_MISMATCH",
1490:             error_detail=(
1491:                 f"No subject digest matches head_sha '{clean_sha}' "
1492:                 f"(found digests: {', '.join(all_digests)})"
1493:             ),
1494:             details=statement,
1495:         )
1496: 
1497:     raw_pred = statement.get("predicate", {})
1498:     if not isinstance(raw_pred, dict):
1499:         return SlsaProvenanceResult(
1500:             verified=False,
1501:             error_code="SLSA_STATEMENT_INVALID",
1502:             error_detail="Statement predicate must be a JSON object",
1503:         )
1504:     pred = raw_pred
1505:     raw_run_details = pred.get("runDetails")
1506:     run_details = raw_run_details if isinstance(raw_run_details, dict) else {}
1507:     raw_rd_builder = run_details.get("builder")
1508:     raw_pred_builder = pred.get("builder")
1509:     if isinstance(raw_rd_builder, dict):
1510:         builder = raw_rd_builder.get("id") or ""
1511:     elif isinstance(raw_pred_builder, dict):
1512:         builder = raw_pred_builder.get("id") or ""
1513:     else:
1514:         builder = ""
1515:     raw_build_def = pred.get("buildDefinition")
1516:     build_def = raw_build_def if isinstance(raw_build_def, dict) else {}
1517:     build_type = (
1518:         build_def.get("buildType") or pred.get("buildType") or "https://slsa.dev/provenance/v1"
1519:     )
1520:     subj_name = str(matched_subject.get("name", ""))
1521: 
1522:     return SlsaProvenanceResult(
1523:         verified=True,
1524:         builder_id=str(builder or ""),
1525:         build_type=str(build_type or ""),
1526:         subject_name=subj_name,
1527:         matched_digest=clean_sha,
1528:         details=statement,
1529:     )
```
