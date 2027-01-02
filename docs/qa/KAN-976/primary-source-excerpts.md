# KAN-976 Primary Source Excerpts

Extracted programmatically from `348be2e544aee99a58ff67fe2ef41e95dd935326` via `read_text().splitlines()` (1-indexed).
Format: `L<lineno>: <exact disk line>` (ASCII-safe; zero paraphrases).

## `.forgejo/workflows/ci.yml` (843 lines)
### L722-L729: docker-push env and isolated DOCKER_CONFIG
```
L722:   docker-push:
L723:     needs: [lint-type, license-gate, py-unit-fast, web-check-build, web-unit, py-db-tests, py-kanban-api, py-kanban-core, stride-security-gate, perf-budgets, secret-history-gate, docker-build, coverage-gate]
L724:     if: github.ref == 'refs/heads/main' && github.event_name == 'push'
L725:     runs-on: [inferrence1]
L726:     timeout-minutes: 20
L727:     env:
L728:       CI_JOB_NAME: docker-push
L729:       DOCKER_CONFIG: ${{ github.workspace }}/.ci-tmp/docker-config
```
### L771-L773: single candidate tag sha-${{ github.sha }}
```
L771:           push: true
L772:           tags: ${{ secrets.DOCKERHUB_USERNAME }}/thumbs-up-kanban:sha-${{ github.sha }}
L773:           build-args: |
```
### L785-L785: SEC-INFRA-006 deploy/secrets check on digest
```
L785:             docker run --rm --entrypoint /bin/sh "${DOCKERHUB_NAMESPACE}/thumbs-up-kanban@${IMAGE_DIGEST}" -c 'test ! -e /opt/kanban/deploy/secrets'
```
### L794-L796: Trivy gate on exact candidate digest
```
L794:             python3 scripts/ci/run_trivy_gate.py \
L795:               --standalone-image "${DOCKERHUB_NAMESPACE}/thumbs-up-kanban@${IMAGE_DIGEST}"
L796: 
```
### L804-L806: promote :latest via imagetools after gates
```
L804:             docker buildx imagetools create \
L805:               -t "${DOCKERHUB_NAMESPACE}/thumbs-up-kanban:latest" \
L806:               "${DOCKERHUB_NAMESPACE}/thumbs-up-kanban@${IMAGE_DIGEST}"
```
### L816-L820: cosign sign --require-key --volumes-from-self
```
L816:           scripts/ci/run_and_log.sh cosign-sign -- \
L817:             python3 scripts/ci/sign_with_cosign.py \
L818:             --require-key \
L819:             --volumes-from-self \
L820:             --image-digest "${DOCKERHUB_NAMESPACE}/thumbs-up-kanban@${IMAGE_DIGEST}"
```
### L828-L828: sync_dockerhub_readme without --allow-insufficient-scope
```
L828:         run: scripts/ci/run_and_log.sh sync-dockerhub-readme -- python3 scripts/ci/sync_dockerhub_readme.py
```

## `.forgejo/workflows/release.yml` (771 lines)
### L39-L44: workflow_dispatch RELEASE_TAG_REF validation
```
L39:           RELEASE_TAG_REF: ${{ format('refs/tags/{0}', inputs.tag) }}
L40:         run: |
L41:           set -euo pipefail
L42:           if ! [[ "${RELEASE_TAG_REF}" =~ ^refs/tags/v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(-rc\.[1-9][0-9]*)?$ ]]; then
L43:             echo "ERROR: invalid release tag ref: ${RELEASE_TAG_REF}" >&2
L44:             exit 2
```
### L61-L71: annotated tag, main ancestry, and git tag -v
```
L61:           TAG_NAME="${RELEASE_TAG_REF#refs/tags/}"
L62:           if [[ "$(git cat-file -t "refs/tags/${TAG_NAME}")" != "tag" ]]; then
L63:             echo "ERROR: release tag ${TAG_NAME} must be an annotated signed tag." >&2
L64:             exit 2
L65:           fi
L66:           git fetch --no-tags origin refs/heads/main:refs/remotes/origin/main
L67:           if ! git merge-base --is-ancestor "refs/tags/${TAG_NAME}^{commit}" refs/remotes/origin/main; then
L68:             echo "ERROR: release tag ${TAG_NAME} is not reachable from refs/heads/main." >&2
L69:             exit 2
L70:           fi
L71:           scripts/ci/run_and_log.sh verify-tag-signature -- git tag -v "refs/tags/${TAG_NAME}"
```
### L495-L496: coverage-gate combine --keep and --fail-under=95
```
L495:                 "/ci-cov/${GITHUB_SHA}/${GITHUB_RUN_ID}-${GITHUB_RUN_ATTEMPT}/.coverage.release-db-gate" &&
L496:               uv run --no-sync coverage report --fail-under=95
```
### L548-L550: fail closed when DOCKERHUB_USERNAME unset
```
L548:           if [[ -z "${DOCKERHUB_USERNAME:-}" ]]; then
L549:             echo "ERROR: DOCKERHUB_USERNAME secret must be set." >&2
L550:             exit 2
```
### L652-L654: release cosign sign --require-key --volumes-from-self
```
L652:             test -n "${DOCKERHUB_NAMESPACE:-}" || { echo "ERROR: DOCKERHUB_USERNAME secret must be set." >&2; exit 2; }
L653:             for digest in "${DIGEST_STANDALONE}" "${DIGEST_RUNTIME_SLIM}" "${DIGEST_AGENT_RUNNER}" "${DIGEST_SANDBOX}"; do
L654:               python3 scripts/ci/sign_with_cosign.py --require-key --volumes-from-self --image-digest "${DOCKERHUB_NAMESPACE}/thumbs-up-kanban@${digest}"
```

## `scripts/ci/sign_with_cosign.py` (606 lines)
### L211-L214: _resolve_allowed_path
```
L211: def _resolve_allowed_path(path: Path, *, label: str) -> Path:
L212:     _check_raw_path_text(str(path), label=label)
L213:     if path.is_symlink():
L214:         msg = f"Symlink refused for {label}: {path}"
```
### L272-L278: _resolve_docker_config_dir symlink guard
```
L272: def _resolve_docker_config_dir(explicit: Path | None) -> Path | None:
L273:     if explicit is not None:
L274:         if explicit.is_symlink():
L275:             msg = f"Symlink refused for docker config directory: {explicit}"
L276:             raise ValueError(msg)
L277:         cfg_file = explicit / "config.json"
L278:         if cfg_file.is_symlink():
```
### L296-L301: _validate_container_id
```
L296: def _validate_container_id(cid: str) -> str:
L297:     cleaned = cid.strip()
L298:     if not cleaned or not _CONTAINER_ID_RE.fullmatch(cleaned):
L299:         msg = f"Invalid container ID for --volumes-from-self: {cid!r}"
L300:         raise ValueError(msg)
L301:     return cleaned
```
### L312-L319: _base_docker_args sandbox flags
```
L312:         "--rm",
L313:         "--security-opt=no-new-privileges:true",
L314:         "--cap-drop=ALL",
L315:         "--pids-limit=128",
L316:         "--read-only",
L317:         "--tmpfs",
L318:         "/tmp:rw,noexec,nosuid,nodev,size=64m",  # noqa: S108  # Isolated container tmpfs
L319:         "-e",
```
### L327-L339: TOCTOU lstat and --volumes-from-self mount
```
L327:         if not stat.S_ISREG(cfg_stat.st_mode):
L328:             msg = f"Docker config file must be a regular file: {cfg_file}"
L329:             raise ValueError(msg)
L330:         args.extend(["--user", f"{cfg_stat.st_uid}:{cfg_stat.st_gid}"])
L331:         if volumes_from_cid is not None:
L332:             safe_cid = _validate_container_id(volumes_from_cid)
L333:             safe_cfg = _resolve_allowed_path(docker_config_dir, label="DOCKER_CONFIG")
L334:             args.extend(
L335:                 [
L336:                     "--volumes-from",
L337:                     f"{safe_cid}:ro",
L338:                     "-e",
L339:                     f"DOCKER_CONFIG={safe_cfg}",
```

## `scripts/ci/sync_dockerhub_readme.py` (538 lines)
### L145-L150: NoRedirectHandler refuses HTTP redirects
```
L145: class NoRedirectHandler(urllib.request.HTTPRedirectHandler):
L146:     """Fail closed on HTTP redirects to prevent credential leakage or SSRF."""
L147: 
L148:     def redirect_request(  # noqa: PLR0913, PLR0917
L149:         self,
L150:         req: urllib.request.Request,
```
### L189-L192: bounded response read MAX_RESPONSE_BYTES + 1
```
L189:             raw_bytes = resp.read(MAX_RESPONSE_BYTES + 1)
L190:             if len(raw_bytes) > MAX_RESPONSE_BYTES:
L191:                 msg = f"Docker Hub API response exceeded {MAX_RESPONSE_BYTES} bytes."
L192:                 raise DockerHubSyncError(msg)
```

## `scripts/release/publish_github_release.py` (1481 lines)
### L170-L176: _sanitize_commit_subject
```
L170: def _sanitize_commit_subject(subject: str) -> str:
L171:     """Sanitize commit subject lines for safe Markdown release notes rendering."""
L172:     cleaned = _sanitize_ascii_dashes(subject)
L173:     cleaned = "".join(
L174:         " " if ord(ch) < _ASCII_SPACE_ORD or ord(ch) == _ASCII_DEL_ORD else ch for ch in cleaned
L175:     )
L176:     cleaned = " ".join(cleaned.split())
```
### L802-L807: NoRedirectHandler
```
L802: class NoRedirectHandler(urllib.request.HTTPRedirectHandler):
L803:     """Validate redirects strictly and strip Authorization cross-origin."""
L804: 
L805:     def redirect_request(  # noqa: PLR0913, PLR0917
L806:         self,
L807:         req: urllib.request.Request,
```
### L873-L875: HTTPError bounded exc.read(MAX_RESPONSE_BYTES)
```
L873:             err_body = exc.read(MAX_RESPONSE_BYTES).decode("utf-8", errors="replace")
L874:         except OSError:
L875:             err_body = ""
```
### L1105-L1108: draft-first POST release payload
```
L1105:             "body": ctx.artifacts.release_notes,
L1106:             "draft": True,
L1107:             "prerelease": ctx.prerelease,
L1108:         },
```
### L1167-L1169: atomic PATCH draft: False
```
L1167:         ),
L1168:         payload={"draft": False},
L1169:     )
```
### L1335-L1337: --allow-idempotent-retry CLI flag
```
L1335:         "--allow-idempotent-retry",
L1336:         action="store_true",
L1337:         help="Allow re-running against an existing release only if SHA256SUMS.txt matches.",
```
### L1398-L1403: _resolve_allowed_dir symlink guard
```
L1398: def _resolve_allowed_dir(raw_path: str, *, repo_root: Path, label: str) -> Path:
L1399:     _check_raw_dir_text(raw_path, label=label)
L1400:     if Path(raw_path).is_symlink():
L1401:         msg = f"Refusing symlink {label} directory: {raw_path}"
L1402:         raise ReleaseBundleError(msg)
L1403:     real_target = os.path.realpath(raw_path)
```

## `scripts/ci/verify_github_security_policy.sh` (169 lines)
### L25-L25: strict bash mode
```
L25: set -euo pipefail
```
### L51-L59: fail-closed gh and jq prerequisite checks
```
L51: if ! command -v gh >/dev/null 2>&1; then
L52:   echo "ERROR: gh CLI is required." >&2
L53:   exit 1
L54: fi
L55: 
L56: if ! command -v jq >/dev/null 2>&1; then
L57:   echo "ERROR: jq is required." >&2
L58:   exit 1
L59: fi
```
