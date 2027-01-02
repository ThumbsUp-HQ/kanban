# Primary Source Excerpts: KAN-977

Programmatically extracted from disk (1-indexed). Compact view <= 240 lines.

## .dockerignore:L1-L59 (59 lines) - Nested exclusions and preserved build inputs
```
1: # Version control and environments
2: .git
3: .venv
4: node_modules
5: **/node_modules
6: **/__pycache__
7: *.pyc
8: *.pyo
9: 
10: # QA, reports, and logs
11: docs/qa
12: ci-logs
13: reports
14: .pytest_cache
15: .mypy_cache
16: .ruff_cache
17: **/.ci-tmp
18: .kb-pgsock
19: coverage.xml
20: .coverage*
21: **/coverage
22: 
23: # CI, repo scripts, and security scan metadata
24: # Preserve .npmrc, license-allowlist.toml, deploy/seccomp/, and deploy/standalone/
25: security/
26: scripts/
27: .forgejo/
28: .github/
29: .secret-scan-baseline.json
30: 
31: # Secrets, credentials, and local-only tooling
32: .env*
33: **/.env*
34: *.pem
35: **/*.pem
36: *.key
37: **/*.key
38: cosign.key
39: **/*.p12
40: **/*.pfx
41: **/*.jks
42: **/id_rsa*
43: **/id_ed25519*
44: **/keyring.json
45: **/*.kbbak
46: **/*.dump
47: **/*.sqlite*
48: deploy/secrets
49: deploy/secrets/**
50: **/deploy/secrets
51: **/deploy/secrets/**
52: **/TOOLS.md
53: **/.local
54: 
55: # Local artifacts (preserve kanban/web/build Vite plugins)
56: **/dist
57: **/build
58: !kanban/web/build
59: !kanban/web/build/**
```

## Makefile:L25-L32 (84 lines) - db-new-migration env export
```
25: db-new-migration: export REV := $(value REV)
26: db-new-migration: export MSG := $(value MSG)
27: db-new-migration:
28: 	@test -n "$$REV" || { echo "REV is required"; exit 2; }
29: 	@test -n "$$MSG" || { echo "MSG is required"; exit 2; }
30: 	uv run kanban-ctl db new-migration "--message=$$MSG" -- "$$REV"
31: 
32: db-check-migrations:
```

## Makefile:L49-L63 (84 lines) - image-check-no-secrets, dual hadolint, compose-check header
```
49: image-check-no-secrets: export IMAGE := $(value IMAGE)
50: image-check-no-secrets:
51: 	@test -n "$$IMAGE" || { echo "IMAGE is required"; exit 2; }
52: 	docker run --rm --entrypoint /bin/sh -- "$$IMAGE" -c 'test ! -e /opt/kanban/deploy/secrets && ! find /opt/kanban/deploy -name "*.txt" -print -quit | grep -q .'
53: 
54: hadolint:
55: 	docker run --rm -i hadolint/hadolint@sha256:32dac94127fd60b7b7e3fbfc65e1383b9b5e25c9bfd7b8536de7a539fe68a12d < Dockerfile
56: 	docker run --rm -i hadolint/hadolint@sha256:32dac94127fd60b7b7e3fbfc65e1383b9b5e25c9bfd7b8536de7a539fe68a12d < deploy/ci/Dockerfile.ci-base
57: 
58: compose-check:
59: 	@set -eu; \
60: 	umask 077; \
61: 	staging="$$(mktemp -d)"; \
62: 	trap 'rm -rf "$$staging"' EXIT; \
63: 	mkdir -p "$$staging/deploy/compose" "$$staging/deploy/secrets"; \
```

## Dockerfile:L100-L117 (163 lines) - USER 0:0 setup stages eliminating DL3066
```
100: FROM runtime-slim AS agent-runner
101: USER 0:0
102: # CASCADING CONTRACT [STOR-08]: Persistent mTLS enrollment state root for HOME=/nonexistent runner.
103: RUN install -d -o 65532 -g 65532 -m 0700 /var/lib/kanban-runner && \
104:     printf '#!/bin/sh\nexec /opt/kanban/.venv/bin/python -m agent.remote_runner.cli "$@"\n' > /usr/local/bin/kanban-agent-runner && \
105:     chmod 0755 /usr/local/bin/kanban-agent-runner
106: ENV KB_RUNNER_STATE_DIR=/var/lib/kanban-runner
107: VOLUME /var/lib/kanban-runner
108: USER 65532:65532
109: ENTRYPOINT ["/usr/bin/tini", "--", "kanban-agent-runner"]
110: CMD ["run"]
111: 
112: # Stage 4b: sandbox (extends runtime-slim, runs isolated script runner/worker, non-root UID 10001:10001)
113: FROM runtime-slim AS sandbox
114: USER 0:0
115: RUN groupadd -r -g 10001 sandbox && \
116:     useradd -r -u 10001 -g 10001 -s /usr/sbin/nologin -M -d /nonexistent sandbox && \
117:     install -d -o sandbox -g sandbox -m 0700 /run/kanban/sandbox && \
```

## deploy/ci/Dockerfile.ci-base:L10-L26 (52 lines) - SHELL pipefail, DL3008 ignore, openssh-client
```
10: COPY --from=ghcr.io/astral-sh/uv:0.13.7@sha256:96f40d3904aad8d0bd010539001d36c8e2188b981e1334471a90c4a1d93bb490 /uv /uvx /bin/
11: COPY --from=node-dist /usr/local/bin/node /usr/local/bin/node
12: COPY --from=node-dist /usr/local/lib/node_modules /usr/local/lib/node_modules
13: SHELL ["/bin/bash", "-o", "pipefail", "-c"]
14: # Base image digest is cryptographically pinned; allowing Debian security updates to flow
15: # hadolint ignore=DL3008
16: RUN ln -sf /usr/local/lib/node_modules/corepack/dist/corepack.js /usr/local/bin/corepack && \
17:     corepack enable && \
18:     apt-get update -qq && \
19:     apt-get install -y -qq --no-install-recommends \
20:         ca-certificates \
21:         curl \
22:         git \
23:         gnupg \
24:         make \
25:         openssh-client \
26:         procps && \
```

## database/migrations/scaffold.py:L214-L236 (390 lines) - Escaping, identifier, and symlink guards
```
214:     return repr(value)[1:-1].replace('"', '\\"')
215: 
216: 
217: def _double_quoted_repr(value: str) -> str:
218:     """Render a Python double-quoted string literal escaped safely via repr()."""
219:     return f'"{_escape_docstring_text(value)}"'
220: 
221: 
222: def _validate_identifier(name: str, *, kind: str) -> str:
223:     """Validate SQL identifier (<= 46 chars so idx_<table>_workspace_id <= 63)."""
224:     cleaned = name.strip()
225:     if not IDENTIFIER_PATTERN.match(cleaned):
226:         msg = (
227:             f"Invalid {kind} name '{cleaned}'. Must match pattern "
228:             f"'{IDENTIFIER_PATTERN.pattern}' (keeps idx_<table>_workspace_id <= 63 chars)."
229:         )
230:         raise ValueError(msg)
231:     return cleaned
232: 
233: 
234: def _render_sql_templates(
235:     *,
236:     template: TemplateKind,
```

## database/migrations/validator.py:L330-L348 (751 lines) - Dollar-prefix parser and E'...' lexer check
```
330:     collected = 0
331:     for piece in reversed(out):
332:         chunks.append(piece)
333:         collected += len(piece)
334:         if collected >= _CODE_PREFIX_TAIL_CHARS:
335:             break
336:     tail = "".join(reversed(chunks)).rstrip()
337:     keywords = [kw.upper() for kw in _SQL_KEYWORD_RE.findall(tail)]
338:     if not keywords:
339:         return False
340:     # Check that no punctuation separates the keyword from the dollar tag (e.g. 'AS $$', 'DO $$',
341:     # 'EXECUTE $q$', or 'DO LANGUAGE plpgsql $$').
342:     if not tail.upper().endswith(keywords[-1]):
343:         return False
344:     last_kw = keywords[-1]
345:     if last_kw in {"DO", "AS", "EXECUTE"}:
346:         return True
347:     return (
348:         len(keywords) >= _DO_LANGUAGE_KEYWORD_COUNT
```

## database/migrations/cli.py:L92-L112 (247 lines) - --full/--require-db and static fallback notice
```
92:     """
93:     require_db = bool(getattr(args, "full", False))
94:     raw_db_url = getattr(args, "db_url", None)
95:     if require_db and args.static_only:
96:         sys.stderr.write("Error: --full/--require-db cannot be combined with --static-only.\n")
97:         return 2
98: 
99:     if args.static_only:
100:         report = validate_migrations_static(
101:             alembic_ini_path=args.alembic_ini,
102:             base_dir=args.base_dir,
103:         )
104:     elif raw_db_url:
105:         report = asyncio.run(_run_full_validation(args, str(raw_db_url)))
106:     elif require_db:
107:         env_db_url = os.environ.get("DATABASE_URL")
108:         if not env_db_url or not env_db_url.strip():
109:             sys.stderr.write(
110:                 "Error: --full/--require-db requires --db-url or DATABASE_URL for live DB "
111:                 "catalog validation.\n"
112:             )
```

## database/AGENTS.md:L110-L125 (174 lines) - Template 1 RLS and REVOKE ALL FROM PUBLIC
```
110:         workspace_id = app_current_workspace_id()
111:         AND (
112:             cardinality(app_effective_principal_set()) > 0
113:             OR app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])
114:         )
115:     );
116: 
117: REVOKE ALL ON TABLE {table} FROM PUBLIC;
118: GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE {table} TO kanban_app;
119: GRANT SELECT ON TABLE {table} TO app_rls_reader;
120: ```
121: 
122: #### Template 2: Isolated Table (`kb_auth_owner` / `kb_infra_owner`)
123: For credentials, sessions, and MFA factors. Completely revokes direct table access from `kanban_app` and `app_rls_reader`. Access is permitted exclusively via `SECURITY DEFINER` RPC routines owned by `kb_auth_owner`:
124: 
125: ```sql
```

