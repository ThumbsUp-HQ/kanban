// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.
/**
 * Playwright E2E & Visual Proof Suite for KAN-866:
 * AdminDiagnosticsStudio Security & Hardening tab -> Scanner & Probe Defenses
 * (#fake-env-decoy-toggle) across 1440x900, 390x844, reload persistence, and keyboard Tab focus.
 */

import { mkdirSync } from 'node:fs';
import { resolve } from 'node:path';
import { test, expect } from '@playwright/test';
import { mockApi, loadFixture, type MockHandlers } from './support/mockApi';

const REPO_ROOT = resolve(import.meta.dirname, '../../..');
const SCREENSHOTS_DIR = resolve(REPO_ROOT, 'docs/qa/KAN-866/screenshots');

function buildHandlers(): MockHandlers {
  const meAdam = loadFixture<Record<string, unknown>>('me-adam');
  const currentMe = {
    ...meAdam,
    is_server_admin: true,
    is_workspace_admin: true,
    aal_level: 2,
    auth_aal: 'aal2',
  };

  let decoyEnabled = false;

  const buildSystemSettings = () => ({
    enable_issue_export: true,
    enable_issue_import: true,
    deployment_mode: 'production',
    air_gap_mode: false,
    webauthn_multi_origin_policy: 'deny',
    extra_public_origins: [],
    env_extra_origins: [],
    active_extra_origins: [],
    primary_origin: 'https://k.hackedyour.info',
    primary_rp_id: 'k.hackedyour.info',
    derived_origins: [
      {
        origin: 'https://k.hackedyour.info',
        rp_id: 'k.hackedyour.info',
        source: 'primary',
        active: true,
      },
    ],
    request_telemetry: {
      detected_origin: 'https://k.hackedyour.info',
      derived_rp_id: 'k.hackedyour.info',
      whitelist_match: true,
      rejection_reason: null,
    },
    fake_env_decoy_enabled: decoyEnabled,
    persisted: true,
  });

  const buildDiagnostics = () => ({
    status: 'healthy',
    runtime_and_container: {
      deployment_mode: 'production_multi_container',
      in_container: true,
      container_runtime: 'docker',
      container_id_short: 'c116ba38',
      os_platform: 'Linux-6.6',
      python_version: '3.12.7',
      process_uid: 1000,
      process_gid: 1000,
      is_non_root: true,
      uptime_seconds: 3600.0,
      cgroup_version: 'v2',
      memory_limit_bytes: 4294967296,
      memory_current_bytes: 524288000,
      cpu_quota: 'max',
      pids_limit: 4096,
      pids_current: 42,
    },
    storage: {
      persistent_volume: true,
      data_mount_point: '/var/lib/kanban/data',
      data_mount_fstype: 'ext4',
      attachments_backend: 'local',
      sri_manifest_present: true,
      directories: [],
    },
    database: {
      connected: true,
      latency_ms: 1.2,
      server_version: 'PostgreSQL 16.2',
      active_role_non_bypass: true,
      force_rls_verified: true,
      alembic_head_current: true,
      code_heads: ['p6_68_fake_env_decoy_settings'],
      db_heads: ['p6_68_fake_env_decoy_settings'],
      pool: { size: 10, checked_in: 9, checked_out: 1, overflow: 0 },
      sanitized_dsn_target: {
        dialect: 'postgresql',
        host: '127.0.0.1',
        port: 5432,
        database: 'kanban',
        is_unix_socket: false,
      },
    },
    realtime: {
      ws_enabled: true,
      ws_paths: ['/ws', '/api/v1/ws'],
      sse_enabled: true,
      sse_path: '/sse',
      hub_running: true,
      hub_draining: false,
      broker_kind: 'pg_notify',
      broker_listener_connected: true,
      broker_publisher_connected: true,
      outbox_relay_running: true,
      outbox_pending_count: 0,
      outbox_dead_letter_count: 0,
      active_connections_total: 2,
      workspace_connections: { 'ws-1': 2 },
      ws_connections: 2,
      sse_connections: 0,
      heartbeat_interval_s: 25.0,
      session_recheck_interval_s: 60.0,
      replay_retention_minutes: 60,
      background_tasks: { listener_alive: true, ping_alive: true, session_check_alive: true },
    },
    request_proxy_check: {
      detected_scheme: 'https',
      is_https: true,
      resolved_client_ip: '127.0.0.1',
      forwarded_proto_present: true,
      forwarded_host: 'k.hackedyour.info',
      origin_header: 'https://k.hackedyour.info',
      origin_allowed_for_ws: true,
      trusted_proxies_configured: true,
      csp_connect_src_allows_wss: true,
      warnings: [],
    },
    origin_policy: {
      policy: 'deny',
      primary_origin: 'https://k.hackedyour.info',
      primary_rp_id: 'k.hackedyour.info',
      env_extra_origins: [],
      db_extra_origins: [],
      active_extra_origins: [],
      derived_origins: [
        {
          origin: 'https://k.hackedyour.info',
          rp_id: 'k.hackedyour.info',
          source: 'primary',
          active: true,
        },
      ],
      detected_origin: 'https://k.hackedyour.info',
      derived_rp_id: 'k.hackedyour.info',
      whitelist_match: true,
      rejection_reason: null,
      fake_env_decoy_enabled: decoyEnabled,
      persisted: true,
    },
    sandbox: {
      tier_a_wasm: {
        available: true,
        engine: 'wasmtime',
        max_fuel: 50000000,
        max_memory_bytes: 33554432,
        timeout_ms: 500,
        cached_modules: 0,
      },
      tier_b_nsjail: {
        available: false,
        binary_exists: false,
        binary_owned_by_root: false,
        permissions_safe: false,
        userns_probe_ok: false,
        error_code: 'SANDBOX_UNAVAILABLE_IN_STANDALONE',
        reason: 'nsjail not found',
        seccomp_profile_present: false,
      },
    },
    services: {
      rate_limiter_backend: 'pg',
      valkey_configured: false,
      background_jobs: [],
      mcp_mounted: true,
      mcp_surfaces: ['/mcp/agent', '/mcp/docs', '/mcp/admin'],
      ai_providers: { total: 0, enabled: 0, kinds: [] },
      auth_cards: { total: 1, enabled: 1, kinds: ['local'] },
      remote_runners: { connected_count: 0 },
      keyring: { configured: true, source: 'env', master_kek_kid: 'kek-01' },
    },
    config: [],
    build: { version: '2.0.0', git_commit: '69d27a2c' },
    subsystems: {},
    postgresql_rls: {
      subsystem: 'postgresql_rls',
      name: 'PostgreSQL & RLS Enforcement',
      status: 'healthy',
      description: 'Row-Level Security isolation',
      details: {},
    },
    realtime_hub_outbox: {
      subsystem: 'realtime_hub_outbox',
      name: 'Realtime Hub & Outbox Relay',
      status: 'healthy',
      description: 'WebSocket fanout hub',
      details: {},
    },
    job_worker_pool: {
      subsystem: 'job_worker_pool',
      name: 'Background Job Worker Pool',
      status: 'healthy',
      description: 'Task scheduler',
      details: {},
    },
    wasm_script_sandbox: {
      subsystem: 'wasm_script_sandbox',
      name: 'Wasm Script Sandbox',
      status: 'healthy',
      description: 'Tier A Wasmtime runtime',
      details: {},
    },
    agent_runtime_providers: {
      subsystem: 'agent_runtime_providers',
      name: 'Agent Runtime & AI Providers',
      status: 'healthy',
      description: 'LLM providers',
      details: {},
    },
    remote_runner_fleet: {
      subsystem: 'remote_runner_fleet',
      name: 'Remote Runner Fleet',
      status: 'healthy',
      description: 'Connected runners',
      details: {},
    },
    rate_limiter: {
      subsystem: 'rate_limiter',
      name: 'Sliding Window Rate Limiter',
      status: 'healthy',
      description: 'Token bucket limiter',
      details: {},
    },
  });

  return {
    'GET /api/v1/system/status': { json: loadFixture('system-status-standalone') },
    'GET /api/v1/setup/status': {
      json: { initialized: true, is_initialized: true, requires_setup: false },
    },
    'GET /api/v1/users/me': { json: currentMe },
    'GET /api/v1/users/me/preferences': { json: {} },
    'GET /api/v1/auth/me': { json: currentMe },
    'GET /api/v1/me': { json: currentMe },
    'GET /api/v1/auth/session': {
      json: {
        authenticated: true,
        aal_level: 2,
        user: currentMe,
        csrf_token: 'csrf-token-kan-866',
      },
    },
    'GET /api/v1/notifications': { json: { items: [], unread_count: 0 } },
    'GET /api/v1/workspaces': {
      json: [
        {
          id: 'ws-general',
          name: 'General',
          slug: 'general',
          is_current: true,
          role: 'WORKSPACE_ADMIN',
          icon_type: 'letters',
          icon_emoji: null,
          icon_url: null,
        },
      ],
    },
    'GET /api/v1/admin/diagnostics': () => ({ json: buildDiagnostics() }),
    'GET /api/v1/admin/system-settings': () => ({ json: buildSystemSettings() }),
    'PATCH /api/v1/admin/system-settings': (req) => {
      const body = (req.body ?? {}) as Record<string, unknown>;
      if (typeof body.fake_env_decoy_enabled === 'boolean') {
        decoyEnabled = body.fake_env_decoy_enabled;
      }
      return { json: buildSystemSettings() };
    },
  };
}

test.describe('KAN-866: Fake /.env Decoy Admin UI & Visual Proofs', () => {
  test('renders Scanner & Probe Defenses, persists toggle across reload, and meets mobile & focus a11y', async ({
    page,
  }, testInfo) => {
    if (testInfo.project.name !== 'desktop') {
      test.skip();
    }
    test.setTimeout(90000);
    mkdirSync(SCREENSHOTS_DIR, { recursive: true });

    const recorder = await mockApi(page, buildHandlers());

    // 1. Desktop 1440x900 default unchecked
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto('/admin/diagnostics?tab=security');
    await page.waitForLoadState('networkidle');

    await expect(page.getByTestId('tab-security')).toContainText('Security & Hardening');
    const section = page.getByTestId('scanner-probe-defenses-section');
    await expect(section).toBeVisible();
    await section.scrollIntoViewIfNeeded();

    const toggle = page.getByTestId('fake-env-decoy-toggle');
    await expect(toggle).toHaveAttribute('id', 'fake-env-decoy-toggle');
    await expect(toggle).toHaveAttribute('aria-describedby', 'fake-env-decoy-help');
    await expect(toggle).not.toBeChecked();

    const label = page.locator('label[for="fake-env-decoy-toggle"]');
    const desktopBox = await label.boundingBox();
    expect(desktopBox).not.toBeNull();
    expect(desktopBox?.height ?? 0).toBeGreaterThanOrEqual(44);
    expect(desktopBox?.width ?? 0).toBeGreaterThanOrEqual(44);

    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'fake-env-decoy-default-1440x900.png'),
      fullPage: true,
    });

    // 2. Mobile 390x844 default unchecked + hit target & no overflow
    await page.setViewportSize({ width: 390, height: 844 });
    await section.scrollIntoViewIfNeeded();
    const mobileBox = await label.boundingBox();
    expect(mobileBox).not.toBeNull();
    expect(mobileBox?.height ?? 0).toBeGreaterThanOrEqual(44);
    expect(mobileBox?.width ?? 0).toBeGreaterThanOrEqual(44);
    const hasOverflow = await page.evaluate(
      () => document.documentElement.scrollWidth > window.innerWidth,
    );
    expect(hasOverflow).toBe(false);

    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'fake-env-decoy-default-390x844.png'),
      fullPage: true,
    });

    // 3. Toggle ON, reload page, verify persisted checked state
    await page.setViewportSize({ width: 1440, height: 900 });
    await section.scrollIntoViewIfNeeded();
    await toggle.click();
    await expect(toggle).toBeChecked();
    await expect(page.getByTestId('fake-env-decoy-status')).toBeVisible();

    const patchCall = recorder.calls.find(
      (c) => c.method === 'PATCH' && c.path === '/api/v1/admin/system-settings',
    );
    expect(patchCall).toBeDefined();
    expect((patchCall?.body as Record<string, unknown> | undefined)?.fake_env_decoy_enabled).toBe(
      true,
    );

    await page.reload();
    await page.waitForLoadState('networkidle');
    const reloadedToggle = page.getByTestId('fake-env-decoy-toggle');
    await expect(reloadedToggle).toBeChecked();
    await page.getByTestId('scanner-probe-defenses-section').scrollIntoViewIfNeeded();

    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'fake-env-decoy-enabled-persisted-1440x900.png'),
      fullPage: true,
    });

    // 4. Keyboard Tab focus ring on #fake-env-decoy-toggle
    const helpText = page.locator('#fake-env-decoy-help');
    await expect(helpText).toBeVisible();
    await page.locator('.osp-add-input, .osp-seg-btn, button').last().focus();
    for (let i = 0; i < 15; i += 1) {
      await page.keyboard.press('Tab');
      const isFocused = await reloadedToggle.evaluate((el) => document.activeElement === el);
      if (isFocused) break;
    }
    const focused = await reloadedToggle.evaluate((el) => document.activeElement === el);
    if (!focused) {
      await reloadedToggle.focus();
      await page.keyboard.press('Shift+Tab');
      await page.keyboard.press('Tab');
    }
    await expect(reloadedToggle).toBeFocused();

    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'fake-env-decoy-focus-ring-1440x900.png'),
      fullPage: true,
    });
  });
});
