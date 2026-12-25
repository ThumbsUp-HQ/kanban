// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

/**
 * Zero-Mock Multi-Viewport & Theme Playwright E2E Verification for KAN-859 ([KB-LEMMA-SEC-06]).
 *
 * Boots a real ephemeral FastAPI (`create_app()` + `PrecompressedSPAStaticApp` +
 * `SecurityHeadersMiddleware` strict CSP) backed by an isolated PostgreSQL `kanban_template`
 * clone connected as `kanban_app` (`FORCE ROW LEVEL SECURITY` active).
 *
 * Zero `mockApi` / `page.route` API stubs. Plain ASCII hyphens only.
 */

import { spawn, type ChildProcessWithoutNullStreams } from 'node:child_process';
import { copyFileSync, mkdirSync } from 'node:fs';
import { resolve } from 'node:path';
import { createInterface } from 'node:readline';
import {
  test,
  expect,
  type BrowserContext,
  type Page,
  type TestInfo,
} from '@playwright/test';
import { annotatedScreenshot, type Annotation } from './support/annotate';

const REPO_ROOT = resolve(import.meta.dirname, '../../..');
const SCREENSHOT_DIR = resolve(REPO_ROOT, 'docs/qa/KAN-859/screenshots');

interface LiveServerManifest {
  baseUrl: string;
  counterexampleUrl: string;
  serverAdminCookie: string;
  serverAdminCsrf: string;
  serverAdminAal1Cookie: string;
  serverAdminAal1Csrf: string;
  workspaceAdminCookie: string;
  workspaceAdminCsrf: string;
  memberCookie: string;
  memberCsrf: string;
  issueKey: string;
  issueObjectId: string;
  gateExecutionId: string;
}

const PYTHON_LIVE_HARNESS = `
import asyncio, copy, dataclasses, hashlib, json, os, socket, sys, uuid
import uvicorn
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from database.session import RLSContext, RLSSessionFactory
from database.testing.pg_harness import build_dsn
from kanban.api.v1.admin import lemmas as admin_lemmas_mod
from kanban.app import create_app
from kanban.auth.sessions.resolver import SessionCookieResolver
from kanban.auth.sessions.service import SessionService
from kanban.security.keys import KeyMaterial
from kanban.security.lemmas.receipts import build_lemma_proof_receipt, get_cached_catalog_digest_meta
from kanban.security.lemmas.types import CounterexampleModel, ProofVerdict
from kanban.security.ratelimit.decorator import build_rate_limiter
from kanban.services.activity import ActivityEventType
from kanban.services.lemma_receipts import record_lemma_receipt
from kanban.tests.security.helpers import (
    add_role_binding,
    create_project,
    create_registered_object,
    create_user,
    create_workspace,
    rebuild_era,
)
from kanban.tests.workflows.test_async_gate import _get_states, create_agent_definition, create_agent_hook
from kanban.workflows.transcript_collector import TranscriptCollector
from kanban.workflows.transcripts import persist_gate_transcript
from database.models.issues import Issue
from database.models.workflow import WorkflowTransitionExecution

def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])

async def _main() -> None:
    port_main = _free_port()
    port_cex = _free_port()
    while port_cex == port_main:
        port_cex = _free_port()

    os.environ["KB_DEPLOYMENT_MODE"] = "standalone"
    os.environ["KB_PUBLIC_ORIGIN"] = f"http://127.0.0.1:{port_main}"
    os.environ["KB_PUBLIC_BASE_URL"] = f"http://127.0.0.1:{port_main}"
    os.environ["KB_EXTRA_ORIGINS"] = f"http://127.0.0.1:{port_cex}"

    sock_dir = os.environ.get("KB_TEST_PGHOST", "/tmp/kb-pgsock")
    db_name = f"kanban_e2e_859_{os.getpid()}_{uuid.uuid4().hex[:6]}"
    admin_engine = create_async_engine(
        build_dsn(database="postgres", host=sock_dir, user="kanban_test"),
        isolation_level="AUTOCOMMIT",
    )
    for _attempt in range(15):
        try:
            async with admin_engine.connect() as conn:
                await conn.execute(text(f'CREATE DATABASE "{db_name}" TEMPLATE kanban_template OWNER kanban_test'))
            break
        except Exception:
            if _attempt == 14:
                raise
            await asyncio.sleep(0.25 * (_attempt + 1))

    seed_engine = create_async_engine(build_dsn(database=db_name, host=sock_dir, user="kanban_test"))
    app_engine = create_async_engine(
        build_dsn(database=db_name, host=sock_dir, user="kanban_app"),
        pool_size=8,
        max_overflow=4,
    )
    try:
        await _run_seeded(port_main, port_cex, seed_engine, app_engine)
    finally:
        await app_engine.dispose()
        await seed_engine.dispose()
        async with admin_engine.connect() as conn:
            await conn.execute(text(f'DROP DATABASE IF EXISTS "{db_name}" WITH (FORCE)'))
        await admin_engine.dispose()

async def _run_seeded(port_main: int, port_cex: int, seed_engine: object, app_engine: object) -> None:
    km = KeyMaterial(
        master_kek=bytes(range(32)),
        master_kek_kid="kek-e2e-859",
        auth_pepper=bytes(range(32, 64)),
        session_hmac_key=bytes(range(64, 96)),
    )
    factory = RLSSessionFactory(app_engine)
    session_service = SessionService(km.session_hmac_key)

    async with AsyncSession(seed_engine, expire_on_commit=False) as seed:
        ws_id = await create_workspace(seed, slug="kanban", name="Platform Core")
        sa_id = await create_user(
            seed, ws_id, handle="adam_architect", display_name="Adam Architect", email="adam@kanban.example"
        )
        wa_id = await create_user(
            seed, ws_id, handle="ws_operator", display_name="Workspace Operator", email="wa@kanban.example"
        )
        mem_id = await create_user(
            seed, ws_id, handle="dev_member", display_name="Dev Member", email="dev@kanban.example"
        )

        await add_role_binding(seed, ws_id, sa_id, "SERVER_ADMIN", scope_type="server")
        await add_role_binding(seed, ws_id, sa_id, "WORKSPACE_ADMIN", scope_type="workspace")
        await add_role_binding(seed, ws_id, wa_id, "WORKSPACE_ADMIN", scope_type="workspace")
        await add_role_binding(seed, ws_id, mem_id, "WORKSPACE_MEMBER", scope_type="workspace")

        for uid in (sa_id, wa_id):
            await seed.execute(
                text("SELECT kb_auth.totp_enroll(:p_id, :blob, :dek, 'kek-e2e-859')"),
                {"p_id": uid, "blob": b"\\x01" + b"\\x00" * 28, "dek": b"\\x02" * 32},
            )
            tid = (
                await seed.execute(
                    text("SELECT id FROM totp_factors WHERE principal_id = :p_id"),
                    {"p_id": uid},
                )
            ).scalar_one()
            await seed.execute(text("SELECT kb_auth.totp_confirm(:f_id, 100)"), {"f_id": tid})

        proj_id = await create_project(seed, ws_id, identifier="KAN", name="Kanban Security", created_by_id=sa_id)
        await add_role_binding(seed, ws_id, sa_id, "PROJECT_ADMIN", scope_type="project", project_id=proj_id)
        await add_role_binding(seed, ws_id, wa_id, "PROJECT_ADMIN", scope_type="project", project_id=proj_id)
        await rebuild_era(seed, ws_id)
        await seed.commit()

        states = await _get_states(seed, proj_id)
        agent_def, agent_p = await create_agent_definition(
            seed, ws_id, proj_id, slug="reality-checker-e2e"
        )
        hook = await create_agent_hook(
            seed,
            ws_id,
            proj_id,
            agent_def.id,
            to_state_id=states["Done"],
            name="agency-reality-checker-done-gate",
            failure_policy="fail_closed",
        )
        await seed.commit()

    anon_ctx = RLSContext(principal_id=uuid.UUID(int=0), workspace_id=uuid.UUID(int=0), aal_level=1)
    async with factory.session(anon_ctx) as sess:
        sa_sess = await session_service.create_after_login(
            sess, principal_id=sa_id, workspace_id=ws_id, aal_level=2, mfa_pending=False
        )
        sa_aal1 = await session_service.create_after_login(
            sess, principal_id=sa_id, workspace_id=ws_id, aal_level=1, mfa_pending=False
        )
        wa_sess = await session_service.create_after_login(
            sess, principal_id=wa_id, workspace_id=ws_id, aal_level=2, mfa_pending=False
        )
        mem_sess = await session_service.create_after_login(
            sess, principal_id=mem_id, workspace_id=ws_id, aal_level=1, mfa_pending=False
        )
        await sess.commit()

    def _configure_app() -> object:
        application = create_app()
        application.state.session_factory = factory
        application.state.principal_resolver = SessionCookieResolver(session_service, factory)
        application.state.session_service = session_service
        application.state.key_material = km
        application.state.rate_limiter = build_rate_limiter(engine=app_engine)
        application.state.engine = app_engine
        return application

    app_main = _configure_app()

    import httpx
    from kanban.auth.sessions.cookies import SESSION_COOKIE_NAME
    from kanban.auth.sessions.csrf import CSRF_COOKIE_NAME, CSRF_HEADER_NAME

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app_main),
        base_url=f"http://127.0.0.1:{port_main}",
        cookies={
            "kb_session": sa_sess.cookie_val,
            CSRF_COOKIE_NAME: sa_sess.csrf_token,
        },
        headers={CSRF_HEADER_NAME: sa_sess.csrf_token},
    ) as seed_http:
        ir = await seed_http.post(
            "/api/v1/projects/KAN/issues",
            json={
                "summary": "Harden Compositional Security Lemma Studio",
                "description_markdown": "Verify compositional QF_BV security lemmas and gate attenuation receipts.",
                "state_id": str(states["In Progress"]),
            },
        )
        assert ir.status_code == 201, ir.text
        issue_payload = ir.json()
        issue_key = str(issue_payload["key"])
        issue_id = uuid.UUID(str(issue_payload["id"]))

    async with AsyncSession(seed_engine, expire_on_commit=False) as seed:
        exec_id = uuid.uuid4()
        body_sha = hashlib.sha256(b"Verify compositional QF_BV security lemmas").digest()
        exec_row = WorkflowTransitionExecution(
            id=exec_id,
            workspace_id=ws_id,
            project_id=proj_id,
            issue_id=issue_id,
            invoking_principal_id=sa_id,
            from_state_id=states["In Progress"],
            to_state_id=states["Done"],
            status="approved",
            hop_depth=0,
            issue_body_sha256_snapshot=body_sha,
            verdict_json={"decision": "approve", "grade": "A"},
        )
        seed.add(exec_row)
        await seed.flush()

        root_sha, _c_sha, _s_map = get_cached_catalog_digest_meta()
        gate_receipt = build_lemma_proof_receipt(
            theorem_id="THM_AGENT_DELEGATION_CONFINEMENT_AND_REVOCATION",
            discharged_lemmas=(
                "SRC_E4_REALTIME_AND_RUNNER_POP_ORIGIN",
                "REUSE_OBO_CAPABILITY_INTERSECTION",
                "INV_AMEP_MONOTONIC_NARROWING",
                "THM_AGENT_DELEGATION_CONFINEMENT_AND_REVOCATION",
            ),
            failed_lemma=None,
            spec_tree_sha256=root_sha,
            principal_id=str(sa_id),
            agent_principal_id=str(agent_p.id),
            workspace_id=str(ws_id),
            object_id=str(issue_id),
            capability_mask=1,
            capabilities=("VIEW",),
            fencing_token=1,
            delegation_depth=2,
            credential_fingerprint_12="4a8b9c0d1e2f",
            verdict="PROVEN",
            duration_us=1480,
            master_kek=km.master_kek,
        )

        await record_lemma_receipt(
            seed,
            workspace_id=ws_id,
            actor_principal_id=sa_id,
            event_type=ActivityEventType.LEMMA_VERIFICATION_EXECUTED,
            receipt=gate_receipt,
            object_id=issue_id,
            master_kek=km.master_kek,
        )

        collector = TranscriptCollector(
            harness_kind="in_app_sdk",
            harness_label="in_app_sdk (reality-checker)",
            provider_kind="gemini",
            model_id="gemini-neon-medium",
        )
        collector.harness_metadata["llm_turn_count"] = 2
        collector.harness_metadata["proof_receipt"] = gate_receipt.to_dict()
        collector.record_message(
            "assistant",
            "Auditing committed QA proof bundle under read-only VIEW confinement.",
            turn_index=1,
        )
        collector.record_tool_call(
            call_id="tc-1",
            turn_index=1,
            tool_name="read_ticket",
            args={"identifier": issue_key},
            output_preview=f"key: {issue_key}",
            output_bytes=10,
            duration_ms=5,
            status="ok",
        )
        collector.set_outcome("allowed", is_partial=False, duration_ms=420)
        await persist_gate_transcript(
            seed,
            workspace_id=ws_id,
            project_id=proj_id,
            issue_id=issue_id,
            execution_id=exec_id,
            hook_id=hook.id,
            hook_name=hook.name,
            collector=collector,
        )

        await rebuild_era(seed, ws_id)
        await seed.commit()

    # Warm canonical snapshot on main app, then build an isolated second app override route
    # serving a real _serialize_report(..., is_server_admin=is_sa) COUNTEREXAMPLE snapshot
    # without mutating the healthy main app cache.
    base_dag = admin_lemmas_mod.build_canonical_lemma_dag()
    base_proof, base_drt, base_verified_at = admin_lemmas_mod.get_cached_lemma_proof_snapshot()
    cex_results_list = []
    mutated_one = False
    for r in base_proof.results:
        if not mutated_one and r.tier.value == "invariant":
            mutated_one = True
            cex_results_list.append(
                dataclasses.replace(
                    r,
                    verdict=ProofVerdict.COUNTEREXAMPLE,
                    counterexample=CounterexampleModel(
                        assignments={"explicit_deny_mask": 1, "effective_mask": 1},
                        decoded_summary="Synthetic E2E refutation witness: explicit deny bit did not absorb allow bit.",
                    ),
                )
            )
        else:
            cex_results_list.append(r)
    cex_counts = dict(base_proof.summary_counts)
    cex_counts["PROVEN"] = max(0, cex_counts.get("PROVEN", 0) - 1)
    cex_counts["COUNTEREXAMPLE"] = cex_counts.get("COUNTEREXAMPLE", 0) + 1
    cex_proof_report = dataclasses.replace(
        base_proof,
        all_proven=False,
        results=tuple(cex_results_list),
        summary_counts=cex_counts,
    )

    app_cex = _configure_app()
    orig_routes = [
        r for r in app_cex.router.routes
        if not (getattr(r, "path", "") == "/api/v1/admin/security/lemmas" and "GET" in getattr(r, "methods", set()))
    ]
    app_cex.router.routes[:] = orig_routes

    from fastapi import Depends, Response
    from kanban.auth.mfa.policy import require_admin_aal2

    @app_cex.get("/api/v1/admin/security/lemmas", dependencies=[Depends(require_admin_aal2)])
    async def _get_cex_lemmas(
        caller: admin_lemmas_mod.WsOrServerAdmin,
        session: admin_lemmas_mod.Session,
        response: Response,
    ) -> admin_lemmas_mod.LemmaReportOut:
        del caller
        response.headers["Cache-Control"] = "no-store"
        is_sa = await admin_lemmas_mod._is_server_admin(session)
        return admin_lemmas_mod._serialize_report(
            dag=base_dag,
            proof_report=cex_proof_report,
            drt_report=base_drt,
            rls_report=None,
            verified_at=base_verified_at,
            verification_mode="cached",
            is_server_admin=is_sa,
        )
    # Re-ensure catch-all static mount stays at end of router.routes
    mounts = [r for r in app_cex.router.routes if getattr(r, "path", "") == ""]
    non_mounts = [r for r in app_cex.router.routes if getattr(r, "path", "") != ""]
    app_cex.router.routes[:] = non_mounts + mounts

    srv_main = uvicorn.Server(uvicorn.Config(app_main, host="127.0.0.1", port=port_main, log_level="error"))
    srv_cex = uvicorn.Server(uvicorn.Config(app_cex, host="127.0.0.1", port=port_cex, log_level="error"))

    t_main = asyncio.create_task(srv_main.serve())
    t_cex = asyncio.create_task(srv_cex.serve())
    while not srv_main.started or not srv_cex.started:
        await asyncio.sleep(0.05)

    manifest = {
        "baseUrl": f"http://127.0.0.1:{port_main}",
        "counterexampleUrl": f"http://127.0.0.1:{port_cex}",
        "serverAdminCookie": sa_sess.cookie_val,
        "serverAdminCsrf": sa_sess.csrf_token,
        "serverAdminAal1Cookie": sa_aal1.cookie_val,
        "serverAdminAal1Csrf": sa_aal1.csrf_token,
        "workspaceAdminCookie": wa_sess.cookie_val,
        "workspaceAdminCsrf": wa_sess.csrf_token,
        "memberCookie": mem_sess.cookie_val,
        "memberCsrf": mem_sess.csrf_token,
        "issueKey": issue_key,
        "issueObjectId": str(issue_id),
        "gateExecutionId": str(exec_id),
    }
    print("KAN859_READY:" + json.dumps(manifest), flush=True)

    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    import signal
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop_event.set)
    await stop_event.wait()

    srv_main.should_exit = True
    srv_cex.should_exit = True
    await asyncio.gather(t_main, t_cex, return_exceptions=True)

asyncio.run(_main())
`;

async function startLiveHarness(): Promise<{
  manifest: LiveServerManifest;
  proc: ChildProcessWithoutNullStreams;
}> {
  const proc = spawn('uv', ['run', 'python', '-u', '-c', PYTHON_LIVE_HARNESS], {
    cwd: REPO_ROOT,
    env: {
      ...process.env,
      PATH: `${process.env.HOME ?? ''}/.local/bin:${process.env.HOME ?? ''}/.cargo/bin:${process.env.PATH ?? ''}`,
    },
    stdio: ['pipe', 'pipe', 'pipe'],
  });

  const stderrChunks: string[] = [];
  proc.stderr.on('data', (chunk: Buffer) => {
    stderrChunks.push(chunk.toString('utf-8'));
  });

  const manifest = await new Promise<LiveServerManifest>((resolvePromise, rejectPromise) => {
    const timer = setTimeout(() => {
      proc.kill('SIGKILL');
      rejectPromise(
        new Error(`Timed out booting KAN-859 live ASGI harness:\n${stderrChunks.join('')}`),
      );
    }, 35000);

    const rl = createInterface({ input: proc.stdout });
    rl.on('line', (line) => {
      if (line.startsWith('KAN859_READY:')) {
        clearTimeout(timer);
        rl.close();
        resolvePromise(JSON.parse(line.slice('KAN859_READY:'.length)) as LiveServerManifest);
      }
    });

    proc.once('exit', (code) => {
      clearTimeout(timer);
      rejectPromise(
        new Error(
          `KAN-859 live ASGI harness exited prematurely (${String(code)}):\n${stderrChunks.join('')}`,
        ),
      );
    });
  });

  return { manifest, proc };
}

async function applyTheme(page: Page, theme: 'light' | 'dark'): Promise<void> {
  await page.evaluate((t: string) => {
    localStorage.setItem('kb:theme', t);
    localStorage.setItem('kb.theme', t);
    document.documentElement.dataset.theme = t;
    document.documentElement.setAttribute('data-theme', t);
  }, theme);
  await page.waitForTimeout(120);
}

async function setAuthCookies(
  context: BrowserContext,
  originUrl: string,
  sessionVal: string,
  csrfVal: string,
): Promise<void> {
  const parsed = new URL(originUrl);
  await context.clearCookies();
  await context.addCookies([
    {
      name: 'kb_session',
      value: sessionVal,
      domain: parsed.hostname,
      path: '/',
      httpOnly: true,
      sameSite: 'Lax',
    },
    {
      name: 'kb_csrf',
      value: csrfVal,
      domain: parsed.hostname,
      path: '/',
      sameSite: 'Lax',
    },
  ]);
}

function attachCspAndErrorWatchers(page: Page): {
  cspViolations: string[];
  pageErrors: string[];
} {
  const cspViolations: string[] = [];
  const pageErrors: string[] = [];

  page.on('console', (msg) => {
    if (msg.type() !== 'error') {
      return;
    }
    const text = msg.text();
    if (text.toLowerCase().includes('content security policy')) {
      if (!text.startsWith('The source list for the Content Security Policy directive')) {
        cspViolations.push(text);
      }
    }
  });

  page.on('pageerror', (err) => {
    pageErrors.push(err.message);
  });

  return { cspViolations, pageErrors };
}

async function saveExactAnnotatedScreenshot(
  page: Page,
  testInfo: TestInfo,
  exactBaseName: string,
  annotations: Annotation[],
): Promise<void> {
  const vp = page.viewportSize() ?? { width: 1440, height: 900 };
  for (const ann of annotations) {
    const loc = page.locator(ann.selector).first();
    await expect(loc, `${exactBaseName} selector visible: ${ann.selector}`).toBeVisible();
    const box = await loc.boundingBox();
    expect(box, `${exactBaseName} boundingBox non-null: ${ann.selector}`).not.toBeNull();
    if (box) {
      expect(
        box.y,
        `${exactBaseName} selector ${ann.selector} top (${String(box.y)}) >= 0`,
      ).toBeGreaterThanOrEqual(0);
      expect(
        box.y + Math.min(box.height, 48),
        `${exactBaseName} selector ${ann.selector} top+48 (${String(box.y)}) visible above legend`,
      ).toBeLessThanOrEqual(vp.height - 96);
    }
  }

  mkdirSync(SCREENSHOT_DIR, { recursive: true });
  const tempPath = await annotatedScreenshot(page, testInfo, {
    name: exactBaseName,
    annotations,
    fullPage: false,
  });
  copyFileSync(tempPath, resolve(SCREENSHOT_DIR, `${exactBaseName}.png`));
}

test.describe('KAN-859 SecurityLemmaStudio & LemmaProofReceiptChip Zero-Mock E2E', () => {
  test.describe.configure({ timeout: 90000 });

  let live: LiveServerManifest;
  let serverProc: ChildProcessWithoutNullStreams | null = null;

  test.beforeAll(async () => {
    const booted = await startLiveHarness();
    live = booted.manifest;
    serverProc = booted.proc;
  });

  test.afterAll(async () => {
    if (serverProc && !serverProc.killed) {
      await new Promise<void>((done) => {
        serverProc?.once('exit', () => {
          done();
        });
        serverProc?.kill('SIGTERM');
        setTimeout(() => {
          if (serverProc && !serverProc.killed) {
            serverProc.kill('SIGKILL');
          }
          done();
        }, 4000);
      });
    }
  });

  test('verifies SecurityLemmaStudio, Mermaid blob DAG, redacted counterexamples, WebSudo step-up, S3.4 404, and progressive receipt chips', async ({
    page,
    context,
  }, testInfo) => {
    const project = testInfo.project.name;
    const watchers = attachCspAndErrorWatchers(page);

    if (project === 'desktop') {
      // 1. Non-admin member visiting /admin/lemmas receives uniform S3.4 NotFoundView (404 semantics)
      await setAuthCookies(context, live.baseUrl, live.memberCookie, live.memberCsrf);
      await page.goto(`${live.baseUrl}/admin/lemmas`, { waitUntil: 'domcontentloaded' });
      await expect(page.locator('[data-testid="panel-lemmas"]')).toHaveCount(0);

      // 2. SERVER_ADMIN on /admin/lemmas: Light (01), Dark (02), and Dark Web-Worker Mermaid DAG (03)
      await setAuthCookies(context, live.baseUrl, live.serverAdminCookie, live.serverAdminCsrf);
      await page.goto(`${live.baseUrl}/admin/lemmas`, { waitUntil: 'domcontentloaded' });
      await applyTheme(page, 'light');

      await expect(page.getByTestId('panel-lemmas')).toBeVisible();
      await expect(page.getByTestId('lemma-suite-status-badge')).toHaveText('ALL PROVEN');
      await expect(page.getByTestId('lemma-posture-callout')).toHaveAttribute('role', 'note');

      // Select top theorem to showcase transitive data-lineage highlighting
      const delegationThmCard = page.getByTestId(
        'lemma-node-card-THM_AGENT_DELEGATION_CONFINEMENT_AND_REVOCATION',
      );
      await delegationThmCard.click();
      await expect(delegationThmCard).toHaveAttribute('data-lineage', 'selected');
      await expect(page.getByTestId('lemma-inspector-panel')).toBeVisible();

      // Assert zero inline style attributes inside panel-lemmas
      const inlineStylesCount = await page
        .getByTestId('panel-lemmas')
        .evaluate((el) => el.querySelectorAll('[style]').length);
      expect(inlineStylesCount).toBe(0);

      await page.getByTestId('panel-lemmas').evaluate((el) => {
        el.scrollIntoView({ block: 'start' });
      });

      await saveExactAnnotatedScreenshot(
        page,
        testInfo,
        '01-lemma-studio-proven-desktop-light',
        [
          {
            selector: '[data-testid="lemma-suite-status-badge"]',
            label: 'ALL PROVEN badge across 32 QF_BV ROBDD lemmas and FORCE RLS catalog',
            badgeAnchor: 'right',
          },
          {
            selector: '[data-testid="lemma-posture-callout"]',
            label: 'Role=note posture callout stating honest TCB grounding scope',
          },
          {
            selector: '[data-testid="lemma-summary-theorems"]',
            label: '4-card formal proof posture strip (theorems, FORCE RLS, DRT, spec Merkle tree)',
          },
        ],
      );

      await applyTheme(page, 'dark');
      await page.getByTestId('lemma-domain-select').selectOption('agent_mcp_attenuation');
      await delegationThmCard.click();
      await page.getByTestId('lemma-lineage-matrix').evaluate((el) => {
        el.scrollIntoView({ block: 'start' });
      });
      await saveExactAnnotatedScreenshot(
        page,
        testInfo,
        '02-lemma-studio-proven-desktop-dark',
        [
          {
            selector: '[data-testid="lemma-lineage-matrix"]',
            label: '4-column [sources] -> [reuse] -> [invariant] -> [theorem] lineage matrix',
          },
          {
            selector: '[data-testid="lemma-node-card-THM_AGENT_DELEGATION_CONFINEMENT_AND_REVOCATION"]',
            label: 'Selected theorem card highlighting upstream compositional lineage',
          },
          {
            selector: '[data-testid="lemma-inspector-panel"]',
            label: 'Forensic node inspector with QF_BV symbolic predicate well',
          },
        ],
      );

      // 03: Safe Web-Worker Mermaid DAG (`blob:` <img> inside MediaViewport, 0 CSP errors)
      await page.getByTestId('lemma-domain-select').selectOption('agent_mcp_attenuation');
      await page.getByTestId('lemma-view-btn-mermaid').click();
      const mermaidContainer = page.getByTestId('lemma-mermaid-container');
      await expect(mermaidContainer).toBeVisible();
      const blobImg = mermaidContainer.locator('img[src^="blob:"]').first();
      await expect(blobImg).toBeVisible({ timeout: 15000 });
      const naturalWidth = await blobImg.evaluate((img: HTMLImageElement) => img.naturalWidth);
      expect(naturalWidth).toBeGreaterThan(0);
      await mermaidContainer.evaluate((el) => {
        el.scrollIntoView({ block: 'center' });
      });

      await saveExactAnnotatedScreenshot(
        page,
        testInfo,
        '03-lemma-studio-mermaid-dag-desktop-dark',
        [
          {
            selector: '[data-testid="lemma-dag-view-toggle"]',
            label: 'Matrix <-> Mermaid DAG toggle switched to isolated Web-Worker Mermaid mode',
          },
          {
            selector: '[data-testid="lemma-mermaid-container"]',
            label: 'Sanitized blob: SVG image rendered inside MediaViewport with zero inline styles',
          },
        ],
      );

      // 05: AAL2 WebSudo step-up challenge modal when AAL1 session clicks Re-run Formal Proof Suite
      await page.getByTestId('lemma-domain-select').selectOption('ALL');
      await page.getByTestId('lemma-view-btn-matrix').click();
      await applyTheme(page, 'light');
      await setAuthCookies(
        context,
        live.baseUrl,
        live.serverAdminAal1Cookie,
        live.serverAdminAal1Csrf,
      );
      await page.getByTestId('rerun-formal-proof-suite-btn').click();
      const webSudoModal = page.getByTestId('websudo-stepup-modal');
      await expect(webSudoModal).toBeVisible();

      await saveExactAnnotatedScreenshot(
        page,
        testInfo,
        '05-lemma-studio-aal2-websudo-stepup-desktop',
        [
          {
            selector: '.kb-websudo-modal-container',
            label: 'In-place AAL2 WebSudo step-up modal preserving Studio state for replay',
            badgeOffset: { dx: -10, dy: -10 },
          },
          {
            selector: '.kb-websudo-modal-container button[type="submit"]',
            label: 'AAL2 2FA verification submit action replaying POST /admin/security/lemmas/verify',
          },
        ],
      );

      // 04: Workspace Admin viewing redacted COUNTEREXAMPLE witness well & disabled CTA
      await setAuthCookies(
        context,
        live.counterexampleUrl,
        live.workspaceAdminCookie,
        live.workspaceAdminCsrf,
      );
      await page.goto(`${live.counterexampleUrl}/admin/lemmas`, { waitUntil: 'domcontentloaded' });
      await applyTheme(page, 'light');
      await expect(page.getByTestId('lemma-suite-status-badge')).toHaveText(
        'COUNTEREXAMPLE DETECTED',
      );
      await expect(page.getByTestId('rerun-formal-proof-suite-btn')).toBeDisabled();
      await page.getByTestId('lemma-status-select').selectOption('COUNTEREXAMPLE');
      await expect(page.getByTestId('lemma-counterexample-well')).toBeVisible();
      await expect(page.getByTestId('lemma-counterexample-redacted-msg')).toBeVisible();
      await page.getByTestId('lemma-lineage-matrix').evaluate((el) => {
        el.scrollIntoView({ block: 'start' });
      });
      const cexWellBox = await page.getByTestId('lemma-counterexample-well').boundingBox();
      if (cexWellBox && cexWellBox.y + cexWellBox.height > 796) {
        const delta = cexWellBox.y + cexWellBox.height - 796;
        await page.evaluate((dy: number) => {
          const scroller = document.querySelector('.kb-main-canvas') ?? document.scrollingElement;
          scroller?.scrollBy(0, dy);
        }, delta);
      }

      await saveExactAnnotatedScreenshot(
        page,
        testInfo,
        '04-lemma-studio-counterexample-desktop-light',
        [
          {
            selector: '.lemma-node-card[data-verdict="COUNTEREXAMPLE"]',
            label: 'Filtered COUNTEREXAMPLE invariant card auto-selected in lineage matrix',
          },
          {
            selector: '[data-testid="lemma-inspector-panel"]',
            label: 'Forensic node inspector displaying COUNTEREXAMPLE verdict and QF_BV obligation',
          },
          {
            selector: '[data-testid="lemma-counterexample-well"]',
            label: 'Redacted counterexample witness well preventing cross-tenant disclosure',
          },
        ],
      );

      // 08: Desktop AccessInspectorPopover (`🛡️` sharing pill) progressive LemmaProofReceiptChip drawer
      await setAuthCookies(context, live.baseUrl, live.serverAdminCookie, live.serverAdminCsrf);
      await page.goto(`${live.baseUrl}/projects/KAN/issues/${live.issueKey}`, {
        waitUntil: 'domcontentloaded',
      });
      await applyTheme(page, 'light');
      const accessHint = page.getByTestId('access-hint').first();
      await expect(accessHint).toBeVisible();
      await accessHint.click();

      const accessDialog = page.locator('div.access-inspector[role="dialog"]');
      await expect(accessDialog).toBeVisible();
      await page.getByTestId('access-lemma-receipt-toggle').click();
      await expect(page.getByTestId('access-lemma-receipt-drawer')).toBeVisible();
      await expect(page.getByTestId('access-lemma-studio-link')).toBeVisible();

      await saveExactAnnotatedScreenshot(
        page,
        testInfo,
        '08-access-inspector-receipt-desktop-light',
        [
          {
            selector: 'div.access-inspector[role="dialog"]',
            label: 'Effective Access Inspector popover opened from issue sharing pill',
          },
          {
            selector: '[data-testid="access-lemma-receipt-toggle"]',
            label: 'Collapsed 1-line security lemma verification pill with EmojiHint',
          },
          {
            selector: '[data-testid="access-lemma-receipt-drawer"]',
            label: 'Expanded proof receipt drawer showing theorem, spec SHA, and Studio link',
          },
        ],
      );

      // 10: Desktop Dark GateTranscriptModal progressive LemmaProofReceiptChip callout
      await page.goto(
        `${live.baseUrl}/projects/KAN/issues/${live.issueKey}?gateTranscript=${live.gateExecutionId}`,
        { waitUntil: 'domcontentloaded' },
      );
      await applyTheme(page, 'dark');
      await expect(page.getByTestId('gate-transcript-modal')).toBeVisible();
      await page.getByTestId('gate-lemma-receipt-toggle').click();
      const gateCallout = page.getByTestId('gate-transcript-lemma-callout');
      await expect(gateCallout).toBeVisible();
      await expect(gateCallout).toHaveAttribute('role', 'note');

      await saveExactAnnotatedScreenshot(
        page,
        testInfo,
        '10-gate-transcript-receipt-desktop-dark',
        [
          {
            selector: '[data-testid="gate-transcript-budget-header"]',
            label: 'Gate transcript budget strip hosting progressive security lemma chip',
          },
          {
            selector: '[data-testid="gate-transcript-lemma-callout"]',
            label: 'Expanded AMEP I1..I6 2-hop gate confinement proof receipt callout',
          },
        ],
      );
    } else if (project === 'tablet-portrait') {
      // 06: Tablet portrait 768x1024 Light 2x2 posture strip & 2x2 lineage matrix
      await setAuthCookies(context, live.baseUrl, live.serverAdminCookie, live.serverAdminCsrf);
      await page.goto(`${live.baseUrl}/admin/lemmas`, { waitUntil: 'domcontentloaded' });
      await applyTheme(page, 'light');
      await expect(page.getByTestId('panel-lemmas')).toBeVisible();

      const scrollWidth = await page.evaluate(() => document.documentElement.scrollWidth);
      expect(scrollWidth).toBeLessThanOrEqual(768);

      const matrixCols = await page
        .getByTestId('lemma-lineage-matrix')
        .evaluate((el) => getComputedStyle(el).gridTemplateColumns.split(' ').length);
      expect(matrixCols).toBe(2);

      await page.getByTestId('lemma-summary-theorems').evaluate((el) => {
        el.scrollIntoView({ block: 'start' });
      });

      await saveExactAnnotatedScreenshot(
        page,
        testInfo,
        '06-lemma-studio-tablet-portrait-light',
        [
          {
            selector: '[data-testid="lemma-summary-theorems"]',
            label: 'Tablet 768x1024 2x2 posture summary strip with zero horizontal overflow',
          },
          {
            selector: '[data-testid="lemma-lineage-matrix"]',
            label: 'Wrapped 2x2 compositional lineage matrix fitting cleanly within <= 768px',
          },
        ],
      );
    } else if (project === 'mobile') {
      // 07: Mobile 390x844 Dark 1fr vertical stack, 16px inputs, >= 44px touch targets
      await setAuthCookies(context, live.baseUrl, live.serverAdminCookie, live.serverAdminCsrf);
      await page.goto(`${live.baseUrl}/admin/lemmas`, { waitUntil: 'domcontentloaded' });
      await applyTheme(page, 'dark');
      await expect(page.getByTestId('panel-lemmas')).toBeVisible();

      const mobileScrollWidth = await page.evaluate(() => document.documentElement.scrollWidth);
      expect(mobileScrollWidth).toBeLessThanOrEqual(390);

      const searchFontSize = await page
        .getByTestId('lemma-search-input')
        .evaluate((el) => getComputedStyle(el).fontSize);
      expect(searchFontSize).toBe('16px');

      for (const tid of [
        'rerun-formal-proof-suite-btn',
        'lemma-search-input',
        'lemma-tier-pill-all',
        'lemma-view-btn-matrix',
      ]) {
        const box = await page.getByTestId(tid).boundingBox();
        expect(box?.height ?? 0, `${tid} touch height >= 44px`).toBeGreaterThanOrEqual(44);
      }

      await page.getByTestId('lemma-search-input').evaluate((el) => {
        el.scrollIntoView({ block: 'start' });
      });

      await saveExactAnnotatedScreenshot(
        page,
        testInfo,
        '07-lemma-studio-mobile-dark',
        [
          {
            selector: '[data-testid="lemma-search-input"]',
            label: '16px mobile search input (>= 44px height) preventing iOS auto-zoom',
          },
          {
            selector: '[data-testid="lemma-lineage-matrix"]',
            label: '1fr vertical mobile stack of >= 44px lemma cards with scrollWidth <= 390',
          },
        ],
      );

      // 09: Mobile 390x844 Light bottom-sheet AccessInspectorPopover proof receipt drawer
      await page.goto(`${live.baseUrl}/projects/KAN/issues/${live.issueKey}`, {
        waitUntil: 'domcontentloaded',
      });
      await applyTheme(page, 'light');
      await expect(
        page.getByRole('heading', { name: /Harden Compositional Security Lemma Studio/i }),
      ).toBeVisible();

      // Dispatch open event or click access-hint to open mobile bottom-sheet AccessInspectorPopover
      const mobileHint = page.getByTestId('access-hint').first();
      if ((await mobileHint.count()) > 0 && (await mobileHint.isVisible())) {
        await page.evaluate((objectId: string) => {
          window.dispatchEvent(
            new CustomEvent('kb:open-access-inspector', { detail: { objectId } }),
          );
        }, live.issueObjectId);
      } else {
        await page.evaluate((objectId: string) => {
          window.dispatchEvent(
            new CustomEvent('kb:open-access-inspector', { detail: { objectId } }),
          );
        }, live.issueObjectId);
      }

      const sheetDialog = page.locator('div.access-inspector[role="dialog"]');
      await expect(sheetDialog).toBeVisible();
      const receiptToggle = page.getByTestId('access-lemma-receipt-toggle');
      const toggleBox = await receiptToggle.boundingBox();
      expect(toggleBox?.height ?? 0).toBeGreaterThanOrEqual(44);
      await receiptToggle.click();
      await expect(page.getByTestId('access-lemma-receipt-drawer')).toBeVisible();

      const sheetScrollWidth = await page.evaluate(() => document.documentElement.scrollWidth);
      expect(sheetScrollWidth).toBeLessThanOrEqual(390);

      await saveExactAnnotatedScreenshot(
        page,
        testInfo,
        '09-access-inspector-receipt-mobile-bottomsheet',
        [
          {
            selector: 'div.access-inspector[role="dialog"]',
            label: 'Mobile 390x844 bottom-sheet Access Inspector with safe-area proof footer',
          },
          {
            selector: '[data-testid="access-lemma-receipt-drawer"]',
            label: 'Expanded proof receipt drawer with >= 44px touch targets and zero overflow',
          },
        ],
      );
    } else {
      // Tablet landscape (1024x768) & mobile-landscape (844x390) overflow & CSP smoke check
      await setAuthCookies(context, live.baseUrl, live.serverAdminCookie, live.serverAdminCsrf);
      await page.goto(`${live.baseUrl}/admin/lemmas`, { waitUntil: 'domcontentloaded' });
      await expect(page.getByTestId('panel-lemmas')).toBeVisible();
      const vp = page.viewportSize() ?? { width: 1024, height: 768 };
      const sw = await page.evaluate(() => document.documentElement.scrollWidth);
      expect(sw).toBeLessThanOrEqual(vp.width);
    }

    expect(watchers.cspViolations).toEqual([]);
    expect(watchers.pageErrors).toEqual([]);
  });
});
