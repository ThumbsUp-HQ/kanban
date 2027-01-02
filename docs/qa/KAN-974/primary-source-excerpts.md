# KAN-974 Primary Source Excerpts (Generated Directly from Disk)

Base commit: `2f4733a04178ca20e13b07054f8cfeb84b44a3ef`

## .forgejo/workflows/ci.yml L462-L491 (Trusted PR_BASE_SHA baseline extraction and python3 -I -B invocation)
```
462:       - name: Scan full git history for un-allowlisted secrets
463:         shell: bash
464:         env:
465:           PR_BASE_SHA: ${{ github.event.pull_request.base.sha }}
466:         run: |
467:           set -euo pipefail
468:           if [[ "${GITHUB_EVENT_NAME:-}" == "pull_request" ]]; then
469:             if ! [[ "${PR_BASE_SHA:-}" =~ ^[0-9a-f]{40}$ ]]; then
470:               echo "Invalid PR_BASE_SHA for trusted gate checkout" >&2
471:               exit 2
472:             fi
473:             git cat-file -e "${PR_BASE_SHA}^{commit}" 2>/dev/null || git fetch --no-tags --depth=1 origin "${PR_BASE_SHA}"
474:             TRUSTED_DIR="$(mktemp -d)"
475:             trap 'if [[ -n "${TRUSTED_DIR:-}" ]]; then rm -rf -- "${TRUSTED_DIR}"; fi' EXIT
476:             mkdir -p -- "${TRUSTED_DIR}/scripts/ci"
477:             git show "${PR_BASE_SHA}:scripts/ci/run_and_log.sh" > "${TRUSTED_DIR}/scripts/ci/run_and_log.sh"
478:             chmod 0755 "${TRUSTED_DIR}/scripts/ci/run_and_log.sh"
479:             git show "${PR_BASE_SHA}:scripts/ci/secret_scan_gate.py" > "${TRUSTED_DIR}/scripts/ci/secret_scan_gate.py"
480:             git show "${PR_BASE_SHA}:.secret-scan-baseline.json" > "${TRUSTED_DIR}/.secret-scan-baseline.json"
481:             "${TRUSTED_DIR}/scripts/ci/run_and_log.sh" secret-history-gate -- \
482:               python3 -I -B "${TRUSTED_DIR}/scripts/ci/secret_scan_gate.py" \
483:                 --full-history \
484:                 --repo "${PWD}" \
485:                 --baseline "${TRUSTED_DIR}/.secret-scan-baseline.json"
486:           else
487:             scripts/ci/run_and_log.sh secret-history-gate -- \
488:               python3 -I -B scripts/ci/secret_scan_gate.py \
489:                 --full-history \
490:                 --baseline "${PWD}/.secret-scan-baseline.json"
491:           fi
```

## scripts/ci/forgejo_pre_receive_secret_gate.sh L1-L32 (Pre-receive hook symlink checks and exec python3 -I -B)
```
1: #!/usr/bin/env bash
2: # Drop-in Forgejo server-side Git pre-receive hook for ThumbsUp-HQ/kanban.
3: #
4: # Rejects any `git push` introducing un-allowlisted API keys, cloud tokens,
5: # PEM private keys, or internal platform tokens before Forgejo accepts the ref.
6: #
7: # Server installation (on Forgejo host, e.g. 192.168.1.100):
8: #   1. Copy scripts/ci/secret_scan_gate.py and .secret-scan-baseline.json to
9: #      /var/lib/forgejo/hooks/secret-gate/ (readable by the git/forgejo user).
10: #   2. Copy this script to:
11: #      <FORGEJO_REPO_ROOT>/thumbsup-hq/kanban.git/hooks/pre-receive.d/10-secret-gate
12: #      (or configure globally in Forgejo's global hooks directory).
13: #   3. chmod +x 10-secret-gate
14: #   4. Requires Python 3.10+ on the Forgejo host (zero pip dependencies).
15: 
16: set -euo pipefail
17: 
18: GATE_DIR="${FORGEJO_SECRET_GATE_DIR:-/var/lib/forgejo/hooks/secret-gate}"
19: SCANNER="${GATE_DIR}/secret_scan_gate.py"
20: BASELINE="${GATE_DIR}/.secret-scan-baseline.json"
21: 
22: if [[ ! -f "$SCANNER" || -L "$SCANNER" ]]; then
23:   echo "ERROR: Forgejo secret gate scanner missing or symlink at ${SCANNER}; failing closed." >&2
24:   exit 1
25: fi
26: 
27: if [[ ! -f "$BASELINE" || -L "$BASELINE" ]]; then
28:   echo "ERROR: Forgejo secret gate baseline missing or symlink at ${BASELINE}; failing closed." >&2
29:   exit 1
30: fi
31: 
32: exec python3 -I -B "$SCANNER" --pre-receive --repo "${GIT_DIR:-.}" --baseline "$BASELINE"
```

## scripts/ci/secret_scan_gate.py L283-L334 (Symlink-safe parent walk and O_NOFOLLOW regular-file reader)
```
283: 
284: 
285: def _normalize_repo_path(path: str) -> str:
286:     return path.replace("\\", "/").removeprefix("./")
287: 
288: 
289: def _validate_no_symlink_components(path: Path) -> None:
290:     """Reject any symlink along `path` or its parent directories via lstat."""
291:     candidate = path if path.is_absolute() else (Path.cwd() / path)
292:     parts = candidate.parts
293:     current = Path(parts[0])
294:     for segment in parts[1:]:
295:         if segment == "..":
296:             msg = f"Parent traversal '..' rejected in baseline path: {path}"
297:             raise SecretGateError(msg)
298:         if segment == ".":
299:             continue
300:         current = current / segment
301:         try:
302:             st = os.lstat(current)
303:         except FileNotFoundError:
304:             return
305:         if stat.S_ISLNK(st.st_mode):
306:             msg = f"Symlink component rejected in baseline path: {current}"
307:             raise SecretGateError(msg)
308: 
309: 
310: def _read_regular_file_nofollow(path: Path) -> bytes:
311:     """Open and read a regular file rejecting symlinks on the target and every parent."""
312:     _validate_no_symlink_components(path)
313:     flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
314:     try:
315:         fd = os.open(path, flags)
316:     except OSError as exc:
317:         msg = f"Unable to open baseline file safely ({path}): {exc}"
318:         raise SecretGateError(msg) from exc
319:     try:
320:         st = os.fstat(fd)
321:         if not stat.S_ISREG(st.st_mode):
322:             msg = f"Baseline path must be a regular file: {path}"
323:             raise SecretGateError(msg)
324:         chunks: list[bytes] = []
325:         while True:
326:             chunk = os.read(fd, 65_536)
327:             if not chunk:
328:                 break
329:             chunks.append(chunk)
330:         return b"".join(chunks)
331:     finally:
332:         os.close(fd)
333: 
334: 
```

## scripts/ci/secret_scan_gate.py L472-L507 (Scoped baseline v1 schema/expiry/path/commit validation)
```
472:     reason = item.get("reason")
473:     reviewer = item.get("reviewer")
474: 
475:     if not isinstance(rule_id, str) or not RULE_ID_RE.fullmatch(rule_id):
476:         msg = f"Baseline entry {idx}: invalid rule_id {rule_id!r}"
477:         raise SecretGateError(msg)
478:     if not isinstance(sha256, str) or not SHA256_HEX_RE.fullmatch(sha256):
479:         msg = f"Baseline entry {idx}: sha256 must be a 64-character lowercase hex digest"
480:         raise SecretGateError(msg)
481:     if not isinstance(preview, str) or "...<len=" not in preview:
482:         msg = f"Baseline entry {idx}: preview must be redacted with '...<len='"
483:         raise SecretGateError(msg)
484:     if not isinstance(reason, str) or not reason.strip():
485:         msg = f"Baseline entry {idx}: reason must be a non-empty string"
486:         raise SecretGateError(msg)
487:     if not isinstance(reviewer, str) or not reviewer.strip():
488:         msg = f"Baseline entry {idx}: reviewer must be a non-empty string"
489:         raise SecretGateError(msg)
490: 
491:     return BaselineEntry(
492:         rule_id=rule_id,
493:         sha256=sha256,
494:         preview=preview,
495:         reason=reason,
496:         paths=_parse_paths(item.get("paths"), idx),
497:         commits=_parse_commits(item.get("commits"), idx),
498:         expires_at=_parse_iso_date(item.get("expires_at"), idx),
499:         reviewer=reviewer,
500:     )
501: 
502: 
503: def load_baseline(baseline_path: Path | None, *, required: bool = False) -> BaselineAllowlist:
504:     """Load and strictly validate scoped SHA-256 entries from `.secret-scan-baseline.json`."""
505:     if baseline_path is None:
506:         return BaselineAllowlist.empty()
507:     _validate_no_symlink_components(baseline_path)
```

## scripts/ci/secret_scan_gate.py L633-L671 (Commit-scoped occurrence collection via git log --cc --raw)
```
633: def _collect_commit_occurrences(rev_args: list[str], cwd: Path) -> dict[str, set[tuple[str, str]]]:
634:     """Collect exact `oid -> {(commit, path)}` occurrences via `git log --cc --raw`.
635: 
636:     Uses `--cc` (combined diff) so clean merges carrying untouched files from a parent do not
637:     spuriously invalidate commit-scoped baselines, while evil merges introducing new blobs or
638:     conflict resolutions are still recorded and evaluated.
639:     """
640:     raw_log = _run_git(
641:         [
642:             "log",
643:             "--root",
644:             "--cc",
645:             "--raw",
646:             "--no-abbrev",
647:             "--no-renames",
648:             "--format=%x1e%H",
649:             *rev_args,
650:         ],
651:         cwd=cwd,
652:     )
653:     oid_occs: dict[str, set[tuple[str, str]]] = defaultdict(set)
654:     current_commit = ""
655:     for line in raw_log.splitlines():
656:         if not line:
657:             continue
658:         if line.startswith(b"\x1e"):
659:             current_commit = line[1:].decode("ascii", errors="strict")
660:             continue
661:         if not line.startswith(b":") or not current_commit:
662:             continue
663:         meta, sep, path_bytes = line.partition(b"\t")
664:         if not sep:
665:             continue
666:         parts = meta.lstrip(b":").split()
667:         if len(parts) < RAW_META_MIN_FIELDS or (len(parts) - 3) % 2 != 0:
668:             continue
669:         status = parts[-1]
670:         if all(ch == ord("D") for ch in status):
671:             continue
```

