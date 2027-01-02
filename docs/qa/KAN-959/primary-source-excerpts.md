# Primary Source Excerpts for KAN-959 (r3)

Verbatim line-numbered excerpts from `kanban/workflows/attestation_gate.py` (base `main` `f1a72b80c18203154e604fb7ac6e5ad353c8574b`, branch `fix/kan959-r2`).

## Anchored CI URL Regexes (`\Z`-anchored) (`kanban/workflows/attestation_gate.py:L68-L76`)

```python
  68: _RE_GITHUB_ACTIONS_RUN: Final[re.Pattern[str]] = re.compile(
  69:     r"\Ahttps://github\.com/(?P<owner>[^/]+)/(?P<repo>[^/]+)/actions/runs/(?P<run_id>\d+)\Z"
  70: )
  71: _RE_GITHUB_CHECK_RUN: Final[re.Pattern[str]] = re.compile(
  72:     r"\Ahttps://github\.com/(?P<owner>[^/]+)/(?P<repo>[^/]+)/runs/(?P<run_id>\d+)\Z"
  73: )
  74: _RE_GITLAB_PIPELINE: Final[re.Pattern[str]] = re.compile(
  75:     r"\Ahttps://gitlab\.com/(?P<path>.+)/-/pipelines/(?P<pipeline_id>\d+)\Z"
  76: )
```

## _parse_validated_port (URL userinfo and port rejection) (`kanban/workflows/attestation_gate.py:L171-L188`)

```python
 171: def _parse_validated_port(
 172:     parsed: urllib.parse.SplitResult,
 173:     default_port: int,
 174:     *,
 175:     allow_username: bool = False,
 176: ) -> int | None:
 177:     """Reject unexpected userinfo and invalid/out-of-range ports, returning port or None."""
 178:     if parsed.password is not None or "%40" in parsed.netloc.lower():
 179:         return None
 180:     if not allow_username and (parsed.username is not None or "@" in parsed.netloc):
 181:         return None
 182:     try:
 183:         raw_port = parsed.port
 184:     except ValueError:
 185:         return None
 186:     if raw_port is not None and not (_MIN_PORT <= raw_port <= _MAX_PORT):
 187:         return None
 188:     return raw_port if raw_port is not None else default_port
```

## _evaluate_github_check_runs (all-sibling fan-out) (`kanban/workflows/attestation_gate.py:L346-L429`)

```python
 346: def _evaluate_github_check_runs(
 347:     raw_runs: object,
 348:     data: dict[str, Any],
 349:     clean_sha: str,
 350:     run_id: str,
 351: ) -> CiCheckRunResult:
 352:     """Evaluate GitHub check_runs list requiring all matching head_sha siblings to succeed."""
 353:     if not isinstance(raw_runs, list) or not raw_runs:
 354:         return CiCheckRunResult(
 355:             verified=False,
 356:             provider="github",
 357:             status="error",
 358:             head_sha=clean_sha,
 359:             run_id=run_id,
 360:             error_code="CI_CHECK_RUN_FAILED",
 361:             error_detail="GitHub check_runs list is missing or empty",
 362:             details=data,
 363:         )
 364:     if not all(isinstance(r, dict) for r in raw_runs):
 365:         return CiCheckRunResult(
 366:             verified=False,
 367:             provider="github",
 368:             status="error",
 369:             head_sha=clean_sha,
 370:             run_id=run_id,
 371:             error_code="CI_CHECK_RUN_FAILED",
 372:             error_detail="Invalid entry in GitHub check_runs list",
 373:             details=data,
 374:         )
 375:     total_count = data.get("total_count")
 376:     if (
 377:         isinstance(total_count, int)
 378:         and not isinstance(total_count, bool)
 379:         and total_count > len(raw_runs)
 380:     ):
 381:         return CiCheckRunResult(
 382:             verified=False,
 383:             provider="github",
 384:             status="error",
 385:             head_sha=clean_sha,
 386:             run_id=run_id,
 387:             error_code="CI_CHECK_RUN_FAILED",
 388:             error_detail=(
 389:                 f"GitHub check_runs response truncated ({len(raw_runs)} of {total_count})"
 390:             ),
 391:             details=data,
 392:         )
 393:     if any(str(r.get("head_sha") or "").strip().lower() != clean_sha for r in raw_runs):
 394:         return CiCheckRunResult(
 395:             verified=False,
 396:             provider="github",
 397:             status="sha_mismatch",
 398:             head_sha=clean_sha,
 399:             run_id=run_id,
 400:             error_code="CI_CHECK_RUN_FAILED",
 401:             error_detail=f"GitHub check_run head_sha mismatch for expected '{clean_sha}'",
 402:             details=data,
 403:         )
 404:     for run_obj in raw_runs:
 405:         run_status = str(run_obj.get("status") or "").strip().lower()
 406:         conclusion = str(run_obj.get("conclusion") or "").strip().lower()
 407:         if run_status != "completed" or conclusion != "success":
 408:             return CiCheckRunResult(
 409:                 verified=False,
 410:                 provider="github",
 411:                 status=run_status,
 412:                 head_sha=clean_sha,
 413:                 run_id=run_id,
 414:                 conclusion=conclusion,
 415:                 error_code="CI_CHECK_RUN_FAILED",
 416:                 error_detail=(
 417:                     f"GitHub check run concluded with '{conclusion}' (status '{run_status}')"
 418:                 ),
 419:                 details=data,
 420:             )
 421:     return CiCheckRunResult(
 422:         verified=True,
 423:         provider="github",
 424:         status="completed",
 425:         head_sha=clean_sha,
 426:         run_id=run_id,
 427:         conclusion="success",
 428:         details=data,
 429:     )
```

## _evaluate_github_response (GitHub API response dispatcher) (`kanban/workflows/attestation_gate.py:L432-L491`)

```python
 432: def _evaluate_github_response(
 433:     data: object,
 434:     clean_sha: str,
 435:     run_id: str,
 436: ) -> CiCheckRunResult:
 437:     """Evaluate GitHub Actions/Check Runs JSON requiring all matching siblings to succeed."""
 438:     if not isinstance(data, dict):
 439:         return CiCheckRunResult(
 440:             verified=False,
 441:             provider="github",
 442:             status="error",
 443:             head_sha=clean_sha,
 444:             run_id=run_id,
 445:             error_code="CI_CHECK_RUN_FAILED",
 446:             error_detail="Invalid GitHub CI response payload",
 447:         )
 448: 
 449:     if "check_runs" in data:
 450:         return _evaluate_github_check_runs(data["check_runs"], data, clean_sha, run_id)
 451: 
 452:     upstream_sha = str(data.get("head_sha") or "").strip().lower()
 453:     if not upstream_sha or upstream_sha != clean_sha:
 454:         return CiCheckRunResult(
 455:             verified=False,
 456:             provider="github",
 457:             status="sha_mismatch",
 458:             head_sha=clean_sha,
 459:             run_id=run_id,
 460:             error_code="CI_CHECK_RUN_FAILED",
 461:             error_detail=(
 462:                 f"CI run head_sha '{upstream_sha}' does not match expected '{clean_sha}'"
 463:             ),
 464:             details=data,
 465:         )
 466: 
 467:     conclusion = str(data.get("conclusion") or "").strip().lower()
 468:     run_status = str(data.get("status") or "").strip().lower()
 469: 
 470:     if run_status == "completed" and conclusion == "success":
 471:         return CiCheckRunResult(
 472:             verified=True,
 473:             provider="github",
 474:             status="completed",
 475:             head_sha=clean_sha,
 476:             run_id=run_id,
 477:             conclusion=conclusion,
 478:             details=data,
 479:         )
 480: 
 481:     return CiCheckRunResult(
 482:         verified=False,
 483:         provider="github",
 484:         status=run_status,
 485:         head_sha=clean_sha,
 486:         run_id=run_id,
 487:         conclusion=conclusion,
 488:         error_code="CI_CHECK_RUN_FAILED",
 489:         error_detail=f"GitHub action run concluded with '{conclusion}' (status '{run_status}')",
 490:         details=data,
 491:     )
```

## _evaluate_forgejo_response (context dedup and empty-list rejection) (`kanban/workflows/attestation_gate.py:L578-L691`)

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

## _parse_rekor_integrated_time (`kanban/workflows/attestation_gate.py:L1219-L1236`)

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

## _resolve_bundle_check_time (`kanban/workflows/attestation_gate.py:L1239-L1251`)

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

## _matches_oidc_identities (`kanban/workflows/attestation_gate.py:L1254-L1272`)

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

## _validate_in_toto_statement (`kanban/workflows/attestation_gate.py:L1451-L1529`)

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
