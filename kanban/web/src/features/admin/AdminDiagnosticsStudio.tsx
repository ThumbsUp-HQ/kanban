// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import React, { useEffect, useState, type JSX } from 'react';
import { useLocation } from 'react-router';
import { useQuery, useMutation } from '@tanstack/react-query';
import { apiFetch, isAal2StepUpCancelled } from '../../api/client';
import { NotFoundView } from '../../app/routes';
import { LinkAuditorStudio } from './LinkAuditorStudio';
import { SecurityLemmaStudio } from './SecurityLemmaStudio';
import { AdminStudioSubnav } from './AdminStudioSubnav';
import { AdvancedSection } from '../../ui/AdvancedSection';
import { ErrorHelpHint } from '../../components/help/ErrorHelpHint';
import { FieldHelpHint } from '../../components/help/FieldHelpHint';
import { StudioDocLink } from '../../components/help/StudioDocLink';
import { OriginSecurityPolicyPanel, type OriginPolicySnapshotPayload } from './OriginSecurityPolicyPanel';
import { useRealtimeLiveState } from '../../realtime/context';
import './AdminDiagnosticsStudio.css';

export interface SubsystemHealth {
  subsystem: string;
  name: string;
  status: 'healthy' | 'degraded' | 'unhealthy';
  description: string;
  details: Record<string, unknown>;
}

export interface AdminDiagnosticsData {
  status: 'healthy' | 'degraded' | 'unhealthy';
  runtime_and_container: {
    deployment_mode: string;
    in_container: boolean;
    container_runtime: string;
    container_id_short?: string | null;
    os_platform: string;
    python_version: string;
    process_uid?: number | null;
    process_gid?: number | null;
    is_non_root: boolean;
    uptime_seconds: number;
    cgroup_version: string;
    memory_limit_bytes?: number | null;
    memory_current_bytes?: number | null;
    cpu_quota?: string | null;
    pids_limit?: number | null;
    pids_current?: number | null;
  };
  storage: {
    persistent_volume: boolean;
    data_mount_point?: string | null;
    data_mount_fstype?: string | null;
    attachments_backend: string;
    sri_manifest_present: boolean;
    directories: {
      name: string;
      path: string;
      exists: boolean;
      writable: boolean;
      free_bytes: number;
      total_bytes: number;
    }[];
  };
  database: {
    connected: boolean;
    latency_ms: number;
    server_version: string;
    active_role_non_bypass: boolean;
    force_rls_verified: boolean;
    alembic_head_current: boolean;
    code_heads: string[];
    db_heads: string[];
    pool: {
      size: number;
      checked_in: number;
      checked_out: number;
      overflow: number;
    };
    sanitized_dsn_target?: {
      dialect: string;
      host?: string | null;
      port?: number | null;
      database?: string | null;
      is_unix_socket: boolean;
    } | null;
  };
  realtime: {
    ws_enabled: boolean;
    ws_paths: string[];
    sse_enabled: boolean;
    sse_path: string;
    hub_running: boolean;
    hub_draining: boolean;
    broker_kind: string;
    broker_listener_connected: boolean;
    broker_publisher_connected: boolean;
    outbox_relay_running: boolean;
    outbox_pending_count: number;
    outbox_dead_letter_count: number;
    oldest_pending_age_seconds?: number | null;
    last_error?: string | null;
    active_connections_total: number;
    workspace_connections: Record<string, number>;
    ws_connections: number;
    sse_connections: number;
    heartbeat_interval_s: number;
    session_recheck_interval_s: number;
    replay_retention_minutes: number;
    background_tasks: {
      listener_alive: boolean;
      ping_alive: boolean;
      session_check_alive: boolean;
    };
  };
  request_proxy_check: {
    detected_scheme: string;
    is_https: boolean;
    resolved_client_ip?: string | null;
    forwarded_proto_present: boolean;
    forwarded_host?: string | null;
    origin_header?: string | null;
    origin_allowed_for_ws: boolean;
    trusted_proxies_configured: boolean;
    csp_connect_src_allows_wss: boolean;
    warnings: string[];
  };
  sandbox: {
    tier_a_wasm: {
      available: boolean;
      engine: string;
      max_fuel: number;
      max_memory_bytes: number;
      timeout_ms: number;
      cached_modules: number;
    };
    tier_b_nsjail: {
      available: boolean;
      binary_exists: boolean;
      binary_owned_by_root: boolean;
      permissions_safe: boolean;
      userns_probe_ok: boolean;
      error_code?: string | null;
      reason?: string | null;
      seccomp_profile_present: boolean;
    };
  };
  services: {
    rate_limiter_backend: string;
    valkey_configured: boolean;
    background_jobs: Record<string, unknown>[];
    mcp_mounted: boolean;
    mcp_surfaces: string[];
    ai_providers: {
      total: number;
      enabled: number;
      kinds: string[];
    };
    auth_cards: {
      total: number;
      enabled: number;
      kinds: string[];
    };
    remote_runners: {
      connected_count: number;
    };
    keyring: {
      configured: boolean;
      source: string;
      master_kek_kid?: string | null;
    };
  };
  config: {
    key: string;
    subsystem: string;
    value: unknown;
    source: string;
    redacted: boolean;
    notes: string;
  }[];
  build: {
    version: string;
    git_commit?: string | null;
    build_timestamp?: string | null;
    openapi_version?: string | null;
    openapi_bundle_hash?: string | null;
    frontend_bundle_hash?: string | null;
  };
  subsystems: Record<string, SubsystemHealth>;
  postgresql_rls: SubsystemHealth;
  realtime_hub_outbox: SubsystemHealth;
  job_worker_pool: SubsystemHealth;
  wasm_script_sandbox: SubsystemHealth;
  agent_runtime_providers: SubsystemHealth;
  remote_runner_fleet: SubsystemHealth;
  rate_limiter: SubsystemHealth;
  lemma_security?: SubsystemHealth;
  origin_policy?: OriginPolicySnapshotPayload | null;
}

export type SectionTab =
  | 'all'
  | 'health'
  | 'realtime'
  | 'security'
  | 'runtime'
  | 'config'
  | 'links'
  | 'lemmas';

export interface AdminDiagnosticsStudioProps {
  defaultTab?: SectionTab | undefined;
}

const fetchAdmin = apiFetch as unknown as (
  method: 'GET' | 'POST',
  path: string,
  options?: unknown,
) => Promise<unknown>;

function formatTabRealtimeBadge(state: string): { label: string; badgeClass: string } {
  switch (state) {
    case 'open':
      return { label: 'WS Open', badgeClass: 'admin-diag-badge--ok' };
    case 'sse-fallback':
      return { label: 'SSE Fallback', badgeClass: 'admin-diag-badge--warn' };
    case 'reconnecting':
    case 'connecting':
      return { label: state === 'reconnecting' ? 'Reconnecting' : 'Connecting', badgeClass: 'admin-diag-badge--warn' };
    default:
      return { label: 'Closed', badgeClass: 'admin-diag-badge--danger' };
  }
}

export function AdminDiagnosticsStudio({ defaultTab }: AdminDiagnosticsStudioProps): JSX.Element {
  const location = useLocation();
  const tabLiveState = useRealtimeLiveState();
  const tabBadge = formatTabRealtimeBadge(tabLiveState);

  // Determine active tab based on route or prop or query string
  const urlTabParam = new URLSearchParams(location.search).get('tab');
  const queryTab: SectionTab | null =
    urlTabParam === 'security' || urlTabParam === 'origins'
      ? 'security'
      : urlTabParam === 'realtime' ||
          urlTabParam === 'runtime' ||
          urlTabParam === 'config' ||
          urlTabParam === 'links' ||
          urlTabParam === 'lemmas' ||
          urlTabParam === 'all' ||
          urlTabParam === 'health'
        ? urlTabParam
        : null;
  const routeTab: SectionTab = location.pathname.includes('/admin/link-auditor')
    ? 'links'
    : location.pathname.includes('/admin/lemmas')
      ? 'lemmas'
      : 'health';
  const effectiveDefaultTab: SectionTab = queryTab ?? defaultTab ?? routeTab;
  const [selectedTab, setSelectedTab] = useState<SectionTab | null>(null);
  const activeTab: SectionTab = selectedTab ?? effectiveDefaultTab;

  const [configSearch, setConfigSearch] = useState('');
  const [configSubsystemFilter, setConfigSubsystemFilter] = useState('ALL');
  const [wsRtt, setWsRtt] = useState<number | null>(null);
  const [wsProbeState, setWsProbeState] = useState<'idle' | 'probing' | 'connected' | 'error'>('idle');
  const [probeAlert, setProbeAlert] = useState<{ type: 'ok' | 'error'; message: string } | null>(null);
  const [fakeEnvDecoyEnabled, setFakeEnvDecoyEnabled] = useState<boolean | null>(null);
  const [fakeEnvDecoySaving, setFakeEnvDecoySaving] = useState(false);
  const [fakeEnvDecoyError, setFakeEnvDecoyError] = useState<string | null>(null);
  const [fakeEnvDecoyStatus, setFakeEnvDecoyStatus] = useState<string | null>(null);

  // Auth Guard
  const { data: user, isLoading: isUserLoading } = useQuery<{
    is_server_admin?: boolean;
    is_workspace_admin?: boolean;
    aal_level?: number;
    auth_aal?: string;
  }>({
    queryKey: ['auth', 'current-user'],
    queryFn: async () => {
      return (await fetchAdmin('GET', '/api/v1/auth/me')) as {
        is_server_admin?: boolean;
        is_workspace_admin?: boolean;
        aal_level?: number;
        auth_aal?: string;
      };
    },
  });

  // Diagnostics Fetch
  const {
    data: diag,
    isLoading: isDiagLoading,
    refetch,
    isFetching,
  } = useQuery<AdminDiagnosticsData>({
    queryKey: ['admin', 'diagnostics'],
    queryFn: async (): Promise<AdminDiagnosticsData> => {
      return (await fetchAdmin('GET', '/api/v1/admin/diagnostics')) as AdminDiagnosticsData;
    },
    enabled: Boolean(
      user && (user.is_server_admin === true || user.is_workspace_admin === true),
    ),
  });

  const isServerAdmin = user?.is_server_admin === true;
  const securityPanelVisible = activeTab === 'all' || activeTab === 'security';

  useEffect(() => {
    if (!isServerAdmin || !securityPanelVisible) {
      return undefined;
    }
    const mountedRef = { current: true };
    void (async () => {
      try {
        const res = (await apiFetch(
          'GET',
          '/api/v1/admin/system-settings' as never,
        )) as { fake_env_decoy_enabled?: boolean } | undefined;
        if (mountedRef.current && res && typeof res.fake_env_decoy_enabled === 'boolean') {
          setFakeEnvDecoyEnabled(res.fake_env_decoy_enabled);
        }
      } catch (err: unknown) {
        if (!mountedRef.current || isAal2StepUpCancelled(err)) {
          return;
        }
        setFakeEnvDecoyError(
          err instanceof Error ? err.message : 'Failed to load scanner defense settings.',
        );
      }
    })();
    return () => {
      mountedRef.current = false;
    };
  }, [isServerAdmin, securityPanelVisible]);

  const effectiveFakeEnvDecoy =
    fakeEnvDecoyEnabled ?? diag?.origin_policy?.fake_env_decoy_enabled ?? false;

  const handleToggleFakeEnvDecoy = async (nextChecked: boolean): Promise<void> => {
    if (!isServerAdmin || fakeEnvDecoySaving) {
      return;
    }
    setFakeEnvDecoySaving(true);
    setFakeEnvDecoyError(null);
    setFakeEnvDecoyStatus(null);
    try {
      const res = (await apiFetch('PATCH', '/api/v1/admin/system-settings' as never, {
        body: JSON.stringify({ fake_env_decoy_enabled: nextChecked }),
        headers: { 'Content-Type': 'application/json' },
      })) as { fake_env_decoy_enabled?: boolean } | undefined;
      const persistedVal =
        res && typeof res.fake_env_decoy_enabled === 'boolean'
          ? res.fake_env_decoy_enabled
          : nextChecked;
      setFakeEnvDecoyEnabled(persistedVal);
      setFakeEnvDecoyStatus(
        persistedVal
          ? 'Synthetic /.env decoy enabled for unauthenticated scanner probes.'
          : 'Synthetic /.env decoy disabled; /.env returns strict 404 Not Found.',
      );
      void refetch();
    } catch (err: unknown) {
      if (isAal2StepUpCancelled(err)) {
        return;
      }
      setFakeEnvDecoyError(
        err instanceof Error ? err.message : 'Failed to update scanner defense settings.',
      );
    } finally {
      setFakeEnvDecoySaving(false);
    }
  };

  // Realtime Probe Mutation
  const realtimeProbeMutation = useMutation({
    mutationFn: async (): Promise<{
      success: boolean;
      db_latency_ms: number;
      notify_rtt_ms?: number;
      message: string;
    }> => {
      return (await fetchAdmin(
        'POST',
        '/api/v1/admin/diagnostics/probes/realtime',
      )) as {
        success: boolean;
        db_latency_ms: number;
        notify_rtt_ms?: number;
        message: string;
      };
    },
    onSuccess: (data) => {
      setProbeAlert({
        type: data.success ? 'ok' : 'error',
        message: data.message,
      });
    },
    onError: (err: Error) => {
      /* v8 ignore start */
      if (isAal2StepUpCancelled(err)) {
        return;
      }
      /* v8 ignore stop */
      setProbeAlert({
        type: 'error',
        message: err.message.length > 0 ? err.message : 'Realtime probe execution failed',
      });
    },
  });

  // Run live WebSocket probe
  const runWsProbe = () => {
    setWsProbeState('probing');
    const start = performance.now();
    try {
      const scheme = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
      const wsUrl = `${scheme}//${window.location.host}/ws`;
      const sock = new WebSocket(wsUrl);

      sock.onopen = () => {
        sock.send(JSON.stringify({ op: 'ping', req_id: 'probe-studio', client_ts: Date.now() }));
      };

      sock.onmessage = (event: MessageEvent<unknown>) => {
        try {
          if (typeof event.data === 'string') {
            const payload = JSON.parse(event.data) as Record<string, unknown>;
            if (payload.op === 'pong' || payload.type === 'pong') {
              const rtt = Math.round(performance.now() - start);
              setWsRtt(rtt);
              setWsProbeState('connected');
              sock.close();
            }
          }
        } catch {
          // ignore parsing error
        }
      };

      sock.onerror = () => {
        setWsProbeState('error');
        setWsRtt(null);
      };

      setTimeout(() => {
        if (sock.readyState === WebSocket.CONNECTING || sock.readyState === WebSocket.OPEN) {
          sock.close();
          setWsProbeState((prev) => (prev === 'probing' ? 'error' : prev));
          setWsRtt(null);
        }
      }, 1500);
    } catch {
      setWsProbeState('error');
      setWsRtt(null);
    }
  };

  if (isUserLoading) {
    return <div className="admin-diag-loading">Checking administrative credentials...</div>;
  }

  const isAuthorized = Boolean(
    user && (user.is_server_admin === true || user.is_workspace_admin === true),
  );

  if (!isAuthorized) {
    return <NotFoundView />;
  }

  if (isDiagLoading) {
    return <div className="admin-diag-loading">Loading system diagnostics...</div>;
  }

  // Filter config settings
  const filteredConfig = (diag?.config ?? []).filter((item) => {
    const matchesSearch =
      configSearch === '' ||
      item.key.toLowerCase().includes(configSearch.toLowerCase()) ||
      item.subsystem.toLowerCase().includes(configSearch.toLowerCase()) ||
      String(item.value).toLowerCase().includes(configSearch.toLowerCase());
    const matchesSubsystem =
      configSubsystemFilter === 'ALL' || item.subsystem === configSubsystemFilter;
    return matchesSearch && matchesSubsystem;
  });

  const subsystemsList: SubsystemHealth[] = diag?.subsystems
    ? Object.values(diag.subsystems)
    : [];

  return (
    <div className="admin-diag-container" data-testid="admin-diagnostics-studio">
      {/* Header */}
      <header className="admin-diag-header">
        <div>
          <h1 className="admin-diag-title">
            <span aria-hidden="true">🩺</span>
            Unified Admin Diagnostics & Link Inspector Studio
          </h1>
          <p className="admin-diag-subtitle">
            Consolidated system health monitoring, WebSocket and outbox telemetry, container/cgroup
            resource limits, sanitized active configuration, and universal object graph link auditor.
          </p>
        </div>

        <div className="admin-diag-header-actions">
          <span
            className={`admin-diag-badge ${
              wsProbeState === 'connected'
                ? 'admin-diag-badge--ok'
                : wsProbeState === 'error'
                  ? 'admin-diag-badge--danger'
                  : 'admin-diag-badge--warn'
            }`}
            data-testid="ws-probe-badge"
          >
            <span aria-hidden="true">⚡</span>
            {wsProbeState === 'connected'
              ? `WS Live (${String(wsRtt ?? 0)}ms)`
              : wsProbeState === 'probing'
                ? 'Probing WS...'
                : wsProbeState === 'error'
                  ? 'WS Disconnected / Error'
                  : 'WS Ready'}
          </span>

          <button
            type="button"
            className="admin-diag-btn"
            data-testid="run-ws-ping-btn"
            onClick={runWsProbe}
          >
            <span aria-hidden="true">🏓</span>
            Run WS Ping
          </button>

          <button
            type="button"
            className="admin-diag-btn admin-diag-btn--primary"
            data-testid="refresh-diagnostics-btn"
            onClick={() => void refetch()}
            disabled={isFetching}
          >
            <span aria-hidden="true">🔄</span>
            {isFetching ? 'Refreshing...' : 'Refresh Diagnostics'}
          </button>

          <StudioDocLink
            href="/docs/admin-diagnostics-and-link-inspector-studio#executive-summary-and-architecture-overview"
            title="Admin Diagnostics and Link Inspector Documentation"
            testId="diagnostics-doc-link"
          />
        </div>
      </header>

      <AdminStudioSubnav activeTab="diagnostics" isServerAdmin={user?.is_server_admin} />

      {/* Top 4-Card Summary Strip */}
      <section className="admin-diag-summary-section" aria-labelledby="summary-heading">
        <h2 id="summary-heading" className="admin-diag-panel-title">
          <span aria-hidden="true">📊</span>
          System Summary
          <FieldHelpHint
            title="System Operational Summary"
            summary="Real-time operational health telemetry across core transports, runtime environments, configuration, and universal graph links."
            validValues={[
              { label: 'OK (<100ms)', description: 'Healthy connection across DB, Redis, and worker pool' },
              { label: 'DEGRADED', description: 'Elevated latency, replica lag, or fallback channel active' },
              { label: 'DOWN', description: 'Unreachable service, auth failure, or broker disconnected' },
            ]}
            caution="Remediation: Run WS Ping / Refresh Diagnostics, and check container logs & DB/Redis connectivity."
            docHref="/docs/admin-diagnostics-and-link-inspector-studio#real-time-telemetry-and-the-7-core-subsystems"
            testId="system-summary-help"
          />
        </h2>
        <div className="admin-diag-summary-strip" aria-label="System Summary Strip">
        {/* Card 1: Realtime Transport */}
        <div className="admin-diag-summary-card" data-testid="summary-card-realtime">
          <div className="admin-diag-summary-card-header">
            <span className="admin-diag-summary-card-title">Realtime Transport</span>
            <span
              className={`admin-diag-badge ${tabBadge.badgeClass}`}
              data-testid="summary-realtime-badge"
            >
              {tabBadge.label}
            </span>
          </div>
          <div className="admin-diag-summary-card-body">
            {diag?.realtime.active_connections_total ?? 0} Server-wide connections
          </div>
          <div className="admin-diag-summary-card-footer">
            Hub: {diag?.realtime.hub_running ? 'Running' : 'Stopped'} | Relay:{' '}
            {diag?.realtime.outbox_relay_running ? 'Active' : 'Stopped'} | Pending Outbox:{' '}
            {diag?.realtime.outbox_pending_count ?? 0}
          </div>
        </div>

        {/* Card 2: Docker & Runtime */}
        <div className="admin-diag-summary-card" data-testid="summary-card-runtime">
          <div className="admin-diag-summary-card-header">
            <span className="admin-diag-summary-card-title">Docker & Runtime</span>
            <span
              className={`admin-diag-badge ${
                diag?.runtime_and_container.is_non_root
                  ? 'admin-diag-badge--ok'
                  : 'admin-diag-badge--warn'
              }`}
            >
              {diag?.runtime_and_container.is_non_root ? 'Non-Root UID' : 'Root Process'}
            </span>
          </div>
          <div className="admin-diag-summary-card-body">
            {diag?.runtime_and_container.container_runtime === 'docker'
              ? 'Docker Container'
              : diag?.runtime_and_container.container_runtime === 'podman'
                ? 'Podman Container'
                : 'Bare Metal Host'}
          </div>
          <div className="admin-diag-summary-card-footer">
            Cgroup {diag?.runtime_and_container.cgroup_version} | Mode:{' '}
            {diag?.runtime_and_container.deployment_mode}
          </div>
        </div>

        {/* Card 3: Configuration */}
        <div className="admin-diag-summary-card" data-testid="summary-card-config">
          <div className="admin-diag-summary-card-header">
            <span className="admin-diag-summary-card-title">Configuration</span>
            <span className="admin-diag-badge admin-diag-badge--ok">Sanitized</span>
          </div>
          <div className="admin-diag-summary-card-body">
            {diag?.config.length ?? 0} Settings
          </div>
          <div className="admin-diag-summary-card-footer">
            Zero secret leakage | CSP connect-src strict
          </div>
        </div>

        {/* Card 4: Object Graph Links */}
        <div className="admin-diag-summary-card" data-testid="summary-card-links">
          <div className="admin-diag-summary-card-header">
            <span className="admin-diag-summary-card-title">Object Graph Links</span>
            <span className="admin-diag-badge admin-diag-badge--ok">Auditor Ready</span>
          </div>
          <div className="admin-diag-summary-card-body">Universal Links</div>
          <div className="admin-diag-summary-card-footer">
            7-class Link Auditor &amp; Purger embedded
          </div>
        </div>
        </div>
      </section>

      {/* Tabs */}
      <div className="admin-diag-tabs" role="tablist" aria-label="Diagnostics Panels">
        <button
          type="button"
          role="tab"
          aria-selected={activeTab === 'all'}
          className={`admin-diag-tab ${activeTab === 'all' ? 'admin-diag-tab--active' : ''}`}
          data-testid="tab-all"
          onClick={() => { setSelectedTab('all'); }}
        >
          All Panels
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={activeTab === 'health'}
          className={`admin-diag-tab ${activeTab === 'health' ? 'admin-diag-tab--active' : ''}`}
          data-testid="tab-health"
          onClick={() => { setSelectedTab('health'); }}
        >
          System Health (8 Subsystems)
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={activeTab === 'realtime'}
          className={`admin-diag-tab ${activeTab === 'realtime' ? 'admin-diag-tab--active' : ''}`}
          data-testid="tab-realtime"
          onClick={() => { setSelectedTab('realtime'); }}
        >
          WebSockets &amp; Realtime
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={activeTab === 'security'}
          className={`admin-diag-tab ${activeTab === 'security' ? 'admin-diag-tab--active' : ''}`}
          data-testid="tab-security"
          onClick={() => { setSelectedTab('security'); }}
        >
          Security &amp; Hardening
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={activeTab === 'runtime'}
          className={`admin-diag-tab ${activeTab === 'runtime' ? 'admin-diag-tab--active' : ''}`}
          data-testid="tab-runtime"
          onClick={() => { setSelectedTab('runtime'); }}
        >
          Docker &amp; Runtime
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={activeTab === 'config'}
          className={`admin-diag-tab ${activeTab === 'config' ? 'admin-diag-tab--active' : ''}`}
          data-testid="tab-config"
          onClick={() => { setSelectedTab('config'); }}
        >
          Sanitized Configuration
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={activeTab === 'links'}
          className={`admin-diag-tab ${activeTab === 'links' ? 'admin-diag-tab--active' : ''}`}
          data-testid="tab-links"
          onClick={() => { setSelectedTab('links'); }}
        >
          Link Inspector &amp; Purger
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={activeTab === 'lemmas'}
          className={`admin-diag-tab ${activeTab === 'lemmas' ? 'admin-diag-tab--active' : ''}`}
          data-testid="tab-lemmas"
          onClick={() => { setSelectedTab('lemmas'); }}
        >
          <span aria-hidden="true">📐</span> Security Lemmas
        </button>
      </div>

      {probeAlert && (
        <div
          role={probeAlert.type === 'error' ? 'alert' : 'status'}
          className={`admin-diag-panel ${
            probeAlert.type === 'ok' ? 'admin-diag-badge--ok' : 'admin-diag-badge--danger'
          }`}
          data-testid="probe-alert"
        >
          <span>{probeAlert.message}</span>
          {probeAlert.type === 'error' && <ErrorHelpHint error={probeAlert.message} />}
        </div>
      )}

      {/* Panel 1: System Health (8 Subsystems Grid) */}
      {(activeTab === 'all' || activeTab === 'health') && (
        <section aria-labelledby="health-heading">
          <h2 id="health-heading" className="admin-diag-panel-title">
            <span aria-hidden="true">🏥</span>
            Subsystem Operational Health (8 Subsystems)
            <FieldHelpHint
              title="Subsystem Operational Health"
              summary="Real-time operational health telemetry across core subsystems (Database, Realtime Hub, Job Worker, Sandbox, Agents, Runners, Rate Limiter, Security Lemmas) with automated failover and RLS enforcement."
              validValues={[
                { label: 'OK (<100ms)', description: 'Healthy connection across DB, Redis, and worker pool' },
                { label: 'DEGRADED', description: 'Elevated latency, replica lag, or fallback channel active' },
                { label: 'DOWN', description: 'Unreachable service, auth failure, or broker disconnected' },
              ]}
              caution="Remediation: Run WS Ping / Refresh Diagnostics, and check container logs & DB/Redis connectivity."
              docHref="/docs/admin-diagnostics-and-link-inspector-studio#subsystem-telemetry-breakdown"
              testId="subsystem-health-help"
            />
          </h2>
          <div className="admin-diag-subsystems-grid">
            {subsystemsList.map((sub) => (
              <div
                key={sub.subsystem}
                className="admin-diag-subsystem-card"
                data-testid={`subsystem-card-${sub.subsystem}`}
              >
                <div className="admin-diag-subsystem-card-header">
                  <span className="admin-diag-subsystem-card-title">{sub.name}</span>
                  <span
                    className={`admin-diag-badge ${
                      sub.status === 'healthy'
                        ? 'admin-diag-badge--ok'
                        : sub.status === 'degraded'
                          ? 'admin-diag-badge--warn'
                          : 'admin-diag-badge--danger'
                    }`}
                  >
                    {sub.status.toUpperCase()}
                  </span>
                </div>
                <p className="admin-diag-subsystem-card-desc">{sub.description}</p>
                <div className="admin-diag-subsystem-details">
                  {Object.entries(sub.details).map(([k, v]) => (
                    <div key={k} className="admin-diag-detail-row">
                      <span className="admin-diag-detail-key">{k}</span>
                      <span className="admin-diag-detail-val">{String(v)}</span>
                    </div>
                  ))}
                </div>
              </div>
            ))}
          </div>
        </section>
      )}

      {/* Panel 2: WebSockets & Realtime */}
      {(activeTab === 'all' || activeTab === 'realtime') && (
        <section className="admin-diag-panel" data-testid="panel-realtime">
          <h2 className="admin-diag-panel-title">
            <span aria-hidden="true">⚡</span>
            WebSockets &amp; Realtime Transport Telemetry
          </h2>
          <div className="admin-diag-filter-bar">
            <button
              type="button"
              className="admin-diag-btn admin-diag-btn--primary"
              data-testid="run-pg-probe-btn"
              onClick={() => { realtimeProbeMutation.mutate(); }}
              disabled={realtimeProbeMutation.isPending}
            >
              <span aria-hidden="true">📡</span>
              {realtimeProbeMutation.isPending ? 'Testing...' : 'Test PG LISTEN/NOTIFY Broker'}
            </button>
          </div>

          <div className="admin-diag-subsystems-grid">
            <div className="admin-diag-subsystem-card" data-testid="realtime-hub-card">
              <div className="admin-diag-subsystem-card-header">
                <span className="admin-diag-subsystem-card-title">Realtime Hub</span>
                <span
                  className={`admin-diag-badge ${
                    diag?.realtime.hub_running ? 'admin-diag-badge--ok' : 'admin-diag-badge--danger'
                  }`}
                  data-testid="realtime-hub-status-badge"
                >
                  {diag?.realtime.hub_running ? 'Running' : 'Stopped'}
                </span>
              </div>
              <div className="admin-diag-subsystem-details">
                <div className="admin-diag-detail-row">
                  <span className="admin-diag-detail-key">Your connection</span>
                  <span className="admin-diag-detail-val" data-testid="your-connection-state">
                    {tabLiveState}
                  </span>
                </div>
                <div className="admin-diag-detail-row">
                  <span className="admin-diag-detail-key">WebSocket Paths</span>
                  <span className="admin-diag-detail-val">/ws, /api/v1/ws</span>
                </div>
                <div className="admin-diag-detail-row">
                  <span className="admin-diag-detail-key">SSE Path</span>
                  <span className="admin-diag-detail-val">/sse</span>
                </div>
                <div className="admin-diag-detail-row">
                  <span className="admin-diag-detail-key">Server-wide connections</span>
                  <span className="admin-diag-detail-val" data-testid="server-wide-connections">
                    {diag?.realtime.active_connections_total ?? 0}
                  </span>
                </div>
                <div className="admin-diag-detail-row">
                  <span className="admin-diag-detail-key">Heartbeat Ping</span>
                  <span className="admin-diag-detail-val">
                    {diag?.realtime.heartbeat_interval_s ?? 25}s
                  </span>
                </div>
              </div>
            </div>

            <div className="admin-diag-subsystem-card" data-testid="outbox-relay-card">
              <div className="admin-diag-subsystem-card-header">
                <span className="admin-diag-subsystem-card-title">Outbox Relay &amp; Broker</span>
                <span
                  className={`admin-diag-badge ${
                    diag?.realtime.outbox_relay_running
                      ? 'admin-diag-badge--ok'
                      : 'admin-diag-badge--danger'
                  }`}
                  data-testid="outbox-relay-status-badge"
                >
                  {diag?.realtime.outbox_relay_running
                    ? 'Active'
                    : (diag?.realtime.last_error ? 'Unhealthy' : 'Stopped')}
                </span>
              </div>
              <div className="admin-diag-subsystem-details">
                <div className="admin-diag-detail-row">
                  <span className="admin-diag-detail-key">Broker Engine</span>
                  <span className="admin-diag-detail-val">
                    {diag?.realtime.broker_kind ?? 'pg_notify'}
                  </span>
                </div>
                <div className="admin-diag-detail-row">
                  <span className="admin-diag-detail-key">Pending Events</span>
                  <span className="admin-diag-detail-val" data-testid="outbox-pending-count">
                    {diag?.realtime.outbox_pending_count ?? 0}
                  </span>
                </div>
                <div className="admin-diag-detail-row">
                  <span className="admin-diag-detail-key">Oldest Pending Age</span>
                  <span className="admin-diag-detail-val" data-testid="outbox-oldest-age">
                    {diag?.realtime.oldest_pending_age_seconds != null
                      ? `${diag.realtime.oldest_pending_age_seconds.toFixed(1)}s`
                      : 'None'}
                  </span>
                </div>
                <div className="admin-diag-detail-row">
                  <span className="admin-diag-detail-key">Dead Letter Events</span>
                  <span className="admin-diag-detail-val" data-testid="outbox-dead-letter-count">
                    {diag?.realtime.outbox_dead_letter_count ?? 0}
                  </span>
                </div>
                {diag?.realtime.last_error ? (
                  <div className="admin-diag-detail-row admin-diag-detail-row--stacked">
                    <span className="admin-diag-detail-key">Last Relay Error</span>
                    <span
                      className="admin-diag-detail-val admin-diag-detail-val--error"
                      data-testid="outbox-relay-last-error"
                    >
                      {diag.realtime.last_error}
                    </span>
                  </div>
                ) : null}
              </div>
            </div>
          </div>
        </section>
      )}

      {/* Panel 2b: Security & Hardening (WebAuthn Multi-Origin Policy + Scanner & Probe Defenses) */}
      {(activeTab === 'all' || activeTab === 'security') && (
        <section
          className="admin-diag-panel"
          data-testid="panel-security"
          aria-label="Security and Hardening"
        >
          <OriginSecurityPolicyPanel
            mode={isServerAdmin ? 'interactive' : 'readonly'}
            diagnosticsOriginPolicy={diag?.origin_policy ?? null}
            onPolicyUpdated={() => {
              void refetch();
            }}
          />

          <div
            className="admin-diag-decoy-section"
            data-testid="scanner-probe-defenses-section"
          >
            <div className="admin-diag-decoy-header">
              <h3 className="admin-diag-decoy-title">Scanner &amp; Probe Defenses</h3>
              {!isServerAdmin ? (
                <span className="admin-diag-badge" data-testid="fake-env-decoy-readonly-badge">
                  Read-Only (Server Admin required)
                </span>
              ) : null}
            </div>

            {fakeEnvDecoyError ? (
              <div
                className="admin-diag-decoy-alert admin-diag-decoy-alert--error"
                role="alert"
                data-testid="fake-env-decoy-error"
              >
                <span>{fakeEnvDecoyError}</span>
                <ErrorHelpHint error={fakeEnvDecoyError} />
              </div>
            ) : null}

            {fakeEnvDecoyStatus ? (
              <div
                className="admin-diag-decoy-alert admin-diag-decoy-alert--ok"
                role="status"
                data-testid="fake-env-decoy-status"
              >
                {fakeEnvDecoyStatus}
              </div>
            ) : null}

            <div className="admin-diag-decoy-control">
              <div className="admin-diag-decoy-row">
                <label
                  htmlFor="fake-env-decoy-toggle"
                  className="admin-diag-decoy-label"
                >
                  <input
                    id="fake-env-decoy-toggle"
                    type="checkbox"
                    className="admin-diag-decoy-checkbox"
                    data-testid="fake-env-decoy-toggle"
                    aria-describedby="fake-env-decoy-help"
                    checked={effectiveFakeEnvDecoy}
                    disabled={!isServerAdmin || fakeEnvDecoySaving}
                    onChange={(e) => {
                      void handleToggleFakeEnvDecoy(e.target.checked);
                    }}
                  />
                  <span>Serve fake /.env to scanners</span>
                </label>
                {fakeEnvDecoySaving ? (
                  <span
                    className="admin-diag-decoy-saving"
                    role="status"
                    data-testid="fake-env-decoy-saving"
                  >
                    Saving...
                  </span>
                ) : null}
              </div>
              <p id="fake-env-decoy-help" className="admin-diag-decoy-help">
                When enabled, unauthenticated requests to /.env return a synthetic decoy payload
                to waste automated scanner time. Disabled by default. No real secrets or
                environment variables are ever exposed.
              </p>
            </div>
          </div>
        </section>
      )}

      {/* Panel 3: Docker & Runtime */}
      {(activeTab === 'all' || activeTab === 'runtime') && (
        <section className="admin-diag-panel" data-testid="panel-runtime">
          <h2 className="admin-diag-panel-title">
            <span aria-hidden="true">🐳</span>
            Docker, Container &amp; Storage Architecture
          </h2>

          <div className="admin-diag-table-container">
            <table className="admin-diag-table">
              <thead>
                <tr>
                  <th>Storage Volume</th>
                  <th>Mount / Path</th>
                  <th>Status</th>
                  <th>Free Space</th>
                  <th>Total Capacity</th>
                </tr>
              </thead>
              <tbody>
                {(diag?.storage.directories ?? []).map((dir) => (
                  <tr key={dir.name}>
                    <td data-label="Storage Volume">
                      <strong>{dir.name}</strong>
                    </td>
                    <td data-label="Mount / Path">
                      <code className="admin-diag-code">{dir.path}</code>
                    </td>
                    <td data-label="Status">
                      <span
                        className={`admin-diag-badge ${
                          dir.exists && dir.writable
                            ? 'admin-diag-badge--ok'
                            : 'admin-diag-badge--danger'
                        }`}
                      >
                        {dir.exists && dir.writable
                          ? 'Writable'
                          : dir.exists
                            ? 'Read-Only'
                            : 'Missing'}
                      </span>
                    </td>
                    <td data-label="Free Space">{Math.round(dir.free_bytes / (1024 * 1024 * 1024))} GB</td>
                    <td data-label="Total Capacity">{Math.round(dir.total_bytes / (1024 * 1024 * 1024))} GB</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {/* Panel 4: Sanitized Configuration */}
      {(activeTab === 'all' || activeTab === 'config') && (
        <section className="admin-diag-panel" data-testid="panel-config">
          <h2 className="admin-diag-panel-title">
            <span aria-hidden="true">⚙️</span>
            Sanitized Active Configuration
          </h2>

          <div className="admin-diag-filter-bar">
            <input
              type="text"
              className="admin-diag-search-input"
              placeholder="Filter by key, subsystem, or value..."
              value={configSearch}
              onChange={(e) => { setConfigSearch(e.target.value); }}
              data-testid="config-search-input"
            />

            <select
              className="admin-diag-search-input"
              value={configSubsystemFilter}
              onChange={(e) => { setConfigSubsystemFilter(e.target.value); }}
              data-testid="config-subsystem-select"
            >
              <option value="ALL">All Subsystems</option>
              <option value="Auth & AAL2">Auth &amp; AAL2</option>
              <option value="Database & RLS">Database &amp; RLS</option>
              <option value="Realtime & WS">Realtime &amp; WS</option>
              <option value="Storage & Backups">Storage &amp; Backups</option>
              <option value="MCP & OAuth">MCP &amp; OAuth</option>
              <option value="AI & Agents">AI &amp; Agents</option>
              <option value="Security & CSP">Security &amp; CSP</option>
            </select>

            <button
              type="button"
              className="admin-diag-btn"
              data-testid="copy-config-btn"
              onClick={() => {
                void navigator.clipboard.writeText(JSON.stringify(diag?.config, null, 2));
              }}
            >
              <span aria-hidden="true">📋</span>
              Copy Safe JSON Summary
            </button>
          </div>

          <div className="admin-diag-table-container">
            <table className="admin-diag-table">
              <thead>
                <tr>
                  <th>Setting Key</th>
                  <th>Subsystem</th>
                  <th>Effective Value</th>
                  <th>Source</th>
                  <th>Security Notes</th>
                </tr>
              </thead>
              <tbody>
                {filteredConfig.map((item) => (
                  <tr key={item.key}>
                    <td data-label="Setting Key">
                      <code className="admin-diag-code">{item.key}</code>
                    </td>
                    <td data-label="Subsystem">{item.subsystem}</td>
                    <td data-label="Effective Value">
                      {item.redacted ? (
                        <span className="admin-diag-badge admin-diag-badge--warn">[REDACTED]</span>
                      ) : (
                        <span>{String(item.value)}</span>
                      )}
                    </td>
                    <td data-label="Source">
                      <span className="admin-diag-badge">{item.source}</span>
                    </td>
                    <td data-label="Security Notes">{item.notes}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <div className="admin-diag-advanced-wrap">
            <AdvancedSection
              title="Advanced Technical Details"
              summary="Raw sanitized JSON configuration dump and internal runtime subsystem metadata"
              testId="admin-diag-advanced-technical-details"
            >
              <div className="admin-diag-raw-dump-wrap">
                <pre
                  data-testid="admin-diag-raw-config-dump"
                  className="admin-diag-raw-dump"
                >
                  {JSON.stringify(diag?.config, null, 2)}
                </pre>
              </div>
            </AdvancedSection>
          </div>
        </section>
      )}

      {/* Panel 5: Link Inspector & Purger (Embedded AdminObjectLinksPage) */}
      {(activeTab === 'all' || activeTab === 'links') && (
        <section aria-label="Universal Object Graph Link Inspector & Purger" data-testid="panel-links">
          <LinkAuditorStudio />
        </section>
      )}

      {/* Panel 6: Compositional Security Lemma & RLS Equivalence Studio (strictly lazy-loaded) */}
      {activeTab === 'lemmas' && (
        <SecurityLemmaStudio isServerAdmin={Boolean(user?.is_server_admin)} />
      )}
    </div>
  );
}

export { LinkAuditorStudio } from './LinkAuditorStudio';
