# KAN-972 Primary Source Excerpts

Generated programmatically from disk (1-indexed; `EXCERPT_MISMATCHES=0`).

## `.github/actionlint.yaml` (L1-L5 of 5)
```text
1: # actionlint config: declare the project Forgejo self-hosted runner labels (KB-P0-06 / KAN-972).
2: self-hosted-runner:
3:   labels:
4:     - inferrence1
5:     - ephemeral-pr-sandbox
```

## `.forgejo/workflows/ci.yml` (L1-L28 of 843)
```text
1: name: build-test-push
2: 
3: on:
4:   push:
5:     branches:
6:       - "**"
7:   pull_request:
8:     types: [opened, synchronize, reopened, labeled, unlabeled]
9: 
10: permissions:
11:   contents: read
12: 
13: env:
14:   GITHUB_EVENT_NAME: ${{ github.event_name }}
15:   CI_RUNNER_SANDBOX_MODE: ${{ (github.event_name == 'push' && github.ref == 'refs/heads/main') && 'trusted-push' || 'ephemeral-pr' }}
16:   GITHUB_RUN_ID: ${{ github.run_id }}
17:   GITHUB_RUN_ATTEMPT: ${{ github.run_attempt }}
18: 
19: concurrency:
20:   group: ci-${{ github.ref }}
21:   cancel-in-progress: true
22: 
23: jobs:
24:   lint-type:
25:     runs-on: ${{ (github.event_name == 'push' && github.ref == 'refs/heads/main') && fromJSON('["inferrence1"]') || fromJSON('["ephemeral-pr-sandbox"]') }}
26:     if: github.event_name == 'push' || (github.event_name == 'pull_request' && (github.event.pull_request.head.repo.full_name == github.repository || (github.event.action != 'synchronize' && contains(github.event.pull_request.labels.*.name, format('ci:ok:{0}', github.event.pull_request.head.sha)))))
27:     timeout-minutes: 20
28:     env:
```

## `.forgejo/workflows/ci.yml` (L583-L589 of 843)
```text
583:       - name: Upload logs to Dash
584:         if: always() && github.event_name == 'push' && github.ref == 'refs/heads/main'
585:         shell: bash
586:         env:
587:           DASH_TOKEN: ${{ secrets.DASH_TOKEN }}
588:         run: scripts/ci/upload_dash_log.sh docker-build
589: 
```

## `.forgejo/workflows/ci.yml` (L590-L659 of 843)
```text
590:   clear-stale-ci-approval:
591:     runs-on: ["ephemeral-pr-sandbox"]
592:     if: github.event_name == 'pull_request' && github.event.action == 'synchronize'
593:     timeout-minutes: 5
594:     env:
595:       CI_JOB_NAME: clear-stale-ci-approval
596:     steps:
597:       - name: Remove stale SHA-bound CI approval labels on synchronize
598:         shell: bash
599:         env:
600:           PR_NUMBER: ${{ github.event.pull_request.number }}
601:           HEAD_SHA: ${{ github.event.pull_request.head.sha }}
602:           FORGEJO_API_URL: ${{ github.api_url }}
603:           FORGEJO_REPO: ${{ github.repository }}
604:           GH_TOKEN: ${{ github.token }}
605:         run: |
606:           set -euo pipefail
607:           if ! [[ "${PR_NUMBER:-}" =~ ^[0-9]+$ ]] || ! [[ "${HEAD_SHA:-}" =~ ^[0-9a-f]{40}$ ]]; then
608:             echo "clear-stale-ci-approval: invalid PR_NUMBER or HEAD_SHA" >&2
609:             exit 2
610:           fi
611:           if ! [[ "${FORGEJO_REPO:-}" =~ ^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$ ]]; then
612:             echo "clear-stale-ci-approval: invalid FORGEJO_REPO" >&2
613:             exit 2
614:           fi
615:           if [[ -z "${FORGEJO_API_URL:-}" ]] || [[ -z "${GH_TOKEN:-}" ]]; then
616:             echo "Notice: API URL or token missing; stale approvals remain rejected by SHA match"
617:             exit 0
618:           fi
619:           if [[ "${GH_TOKEN}" =~ [[:cntrl:]] ]]; then
620:             echo "clear-stale-ci-approval: rejected malformed GH_TOKEN" >&2
621:             exit 2
622:           fi
623:           curl_cfg="$(umask 077 && mktemp)"
624:           trap 'rm -f -- "${curl_cfg}"' EXIT
625:           escaped_token="${GH_TOKEN//\\/\\\\}"
626:           escaped_token="${escaped_token//\"/\\\"}"
627:           printf 'header = "Authorization: token %s"\n' "${escaped_token}" > "${curl_cfg}"
628:           api_base="${FORGEJO_API_URL%/}/repos/${FORGEJO_REPO}/issues/${PR_NUMBER}/labels"
629:           labels_json="$(curl -sf --max-time 20 --max-redirs 0 -K "${curl_cfg}" "${api_base}" 2>/dev/null || true)"
630:           if [[ -z "${labels_json}" ]]; then
631:             echo "Notice: could not list PR labels (token may be read-only); SHA check blocks stale runs"
632:             exit 0
633:           fi
634:           stale_ids="$(printf '%s' "${labels_json}" | python3 -c '
635:           import json, sys
636:           head_sha = sys.argv[1]
637:           current_label = f"ci:ok:{head_sha}"
638:           try:
639:               items = json.load(sys.stdin)
640:           except Exception:
641:               sys.exit(0)
642:           if not isinstance(items, list):
643:               sys.exit(0)
644:           for item in items:
645:               if not isinstance(item, dict):
646:                   continue
647:               name = str(item.get("name", ""))
648:               label_id = item.get("id")
649:               if not isinstance(label_id, int):
650:                   continue
651:               if name == "ci:approved" or name.startswith("ci:approved:") or (name.startswith("ci:ok:") and name != current_label):
652:                   print(label_id)
653:           ' "${HEAD_SHA}")"
654:           while IFS= read -r lid; do
655:             [[ -z "${lid}" ]] && continue
656:             [[ "${lid}" =~ ^[0-9]+$ ]] || continue
657:             curl -sf --max-time 20 --max-redirs 0 -X DELETE -K "${curl_cfg}" "${api_base}/${lid}" >/dev/null 2>&1 || \
658:               echo "Notice: unable to delete stale label id ${lid} (token may be read-only)"
659:           done <<< "${stale_ids}"
```

## `.forgejo/workflows/ci.yml` (L751-L755 of 843)
```text
751:       - name: Prepare isolated Docker config directory
752:         shell: bash
753:         run: |
754:           mkdir -p -- "${DOCKER_CONFIG}"
755:           chmod 0700 -- "${DOCKER_CONFIG}"
```

## `.forgejo/workflows/release.yml` (L568-L572 of 771)
```text
568:       - name: Prepare isolated Docker config directory
569:         shell: bash
570:         run: |
571:           mkdir -p -- "${DOCKER_CONFIG}"
572:           chmod 0700 -- "${DOCKER_CONFIG}"
```

## `scripts/ci/with_ci_base.sh` (L65-L97 of 227)
```text
65: # Fail closed: default to untrusted ephemeral PR mode unless explicitly trusted-push
66: # (or a pure local developer invocation with no CI/sandbox markers set).
67: _IS_UNTRUSTED_PR=1
68: if [[ "${GITHUB_EVENT_NAME:-}" == "pull_request" ]]; then
69:   _IS_UNTRUSTED_PR=1
70: elif [[ "${_SANDBOX_MODE}" == "trusted-push" ]]; then
71:   _IS_UNTRUSTED_PR=0
72: elif [[ -z "${_SANDBOX_MODE}" ]] && [[ "${CI:-}" != "true" ]] && [[ "${_GH_ACTIONS}" != "true" ]] && [[ -z "${GITHUB_EVENT_NAME:-}" ]]; then
73:   _IS_UNTRUSTED_PR=0
74: fi
75: 
76: LOCK_HASH="$(sha256sum deploy/ci/Dockerfile.ci-base pyproject.toml uv.lock pnpm-lock.yaml | sha256sum | cut -c1-16)"
77: if [[ "${_IS_UNTRUSTED_PR}" -eq 1 ]]; then
78:   PR_SCOPE="$(printf '%s|%s|%s|%s' "${GITHUB_RUN_ID:-}" "${GITHUB_RUN_ATTEMPT:-}" "${GITHUB_SHA:-}" "${WORKDIR_PATH}" | sha256sum | cut -c1-16)"
79:   IMAGE_TAG="kanban-ci-base-pr:${LOCK_HASH}-${PR_SCOPE}"
80: else
81:   IMAGE_TAG="kanban-ci-base:${LOCK_HASH}"
82: fi
83: LOCK_NAME="ci-base-${LOCK_HASH}.lock"
84: LOCK_TIMEOUT="${CI_LOCK_TIMEOUT:-600}"
85: if ! [[ "${LOCK_TIMEOUT}" =~ ^[0-9]+$ ]] || [[ "${LOCK_TIMEOUT}" -lt 1 ]]; then
86:   echo "with_ci_base.sh: invalid CI_LOCK_TIMEOUT (must be positive integer)" >&2
87:   exit 2
88: fi
89: LOCK_IMAGE="python:3.12-slim-bookworm@sha256:935c3c5b12357a7e10caa9c1e6ca5692344d97cf229832ef584be2cec9fc03df"
90: 
91: _do_build() {
92:   if ! docker image inspect "${IMAGE_TAG}" >/dev/null 2>&1; then
93:     DOCKER_BUILDKIT=1 docker build \
94:       --quiet \
95:       -t "${IMAGE_TAG}" \
96:       -f deploy/ci/Dockerfile.ci-base \
97:       . >/dev/null
```

## `scripts/ci/with_ci_base.sh` (L165-L227 of 227)
```text
165: 
166: DOCKER_ARGS=(
167:   --rm
168:   --read-only
169:   --cap-drop=ALL
170:   --cap-add=DAC_OVERRIDE
171:   --cap-add=CHOWN
172:   --cap-add=FOWNER
173:   --security-opt=no-new-privileges:true
174:   --pids-limit=2048
175:   --tmpfs "/tmp:rw,exec,nosuid,size=2g"
176:   --tmpfs "/run:rw,nosuid,size=64m"
177:   --tmpfs "/root:rw,nosuid,size=1g"
178:   --tmpfs "/var/tmp:rw,nosuid,size=128m"
179:   --tmpfs "/var/lib/kanban:rw,nosuid,size=512m"
180:   -v /opt/ci-venv
181:   -v /opt/ci-cache/pnpm-store
182:   -w "${WORKDIR_PATH}"
183:   -e HOME=/root
184:   -e CI=true
185:   -e GITHUB_ACTIONS="${_GH_ACTIONS:-true}"
186:   -e GITHUB_SHA="${GITHUB_SHA:-}"
187:   -e CI_JOB_NAME="${CI_JOB_NAME:-}"
188:   -e KB_TEST_PGHOST="${KB_TEST_PGHOST:-${WORKDIR_PATH}/.kb-pgsock}"
189:   -e KB_TEST_PGSOCKET_DIR="${KB_TEST_PGSOCKET_DIR:-${WORKDIR_PATH}/.kb-pgsock}"
190:   -e UV_CACHE_DIR=/tmp/uv-cache
191:   -e UV_PROJECT_ENVIRONMENT=/opt/ci-venv
192:   -e UV_LINK_MODE=copy
193: )
194: 
195: if [[ "${_IS_UNTRUSTED_PR}" -eq 1 ]]; then
196:   mkdir -p -- "${WORKDIR_PATH}/.ci-tmp/cov" "${WORKDIR_PATH}/.ci-tmp/locks"
197:   DOCKER_ARGS+=(
198:     -v "${WORKDIR_PATH}/.ci-tmp/cov:/ci-cov"
199:     -v "${WORKDIR_PATH}/.ci-tmp/locks:/locks"
200:   )
201: else
202:   DOCKER_ARGS+=(
203:     -v "kanban-ci-cov:/ci-cov"
204:     -v "kanban-ci-locks:/locks"
205:   )
206: fi
207: 
208: for _env_var in GITHUB_RUN_ID GITHUB_RUN_ATTEMPT KB_TEST_SKIP_PG_CHECK KB_TEST_DB_PREFIX COVERAGE_FILE; do
209:   if [[ -n "${!_env_var:-}" ]]; then
210:     DOCKER_ARGS+=(-e "${_env_var}=${!_env_var}")
211:   fi
212: done
213: 
214: if [[ "${_IS_UNTRUSTED_PR}" -eq 0 ]] && [[ -n "${CI:-}" || -f /.dockerenv ]]; then
215:   DOCKER_ARGS+=(--volumes-from "${CID}")
216: else
217:   DOCKER_ARGS+=(-v "${WORKDIR_PATH}:${WORKDIR_PATH}")
218: fi
219: 
220: CMD_ARG="$*"
221: exec docker run "${DOCKER_ARGS[@]}" "${IMAGE_TAG}" bash -c '
222:   workdir="$1"
223:   cmd_str="$2"
224:   export PATH="${PATH}:${workdir}/scripts/ci/bin"
225:   git config --global --add safe.directory "$workdir"
226:   exec bash -c "$cmd_str"
227: ' _ "${WORKDIR_PATH}" "${CMD_ARG}"
```
