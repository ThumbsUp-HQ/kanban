// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { QueryClient } from '@tanstack/react-query';
import {
  bindQueryInvalidation,
  RealtimeClient,
  SSE_EVENT_NAMES,
  WS_FAILURES_BEFORE_SSE,
  WS_HEARTBEAT_TIMEOUT_MS,
  WS_PROBE_INTERVAL_MS,
  type IssueUpdatedEventDetail,
} from '../realtime.ts';
import { qk } from '../queryKeys.ts';

class MockWebSocket {
  static readonly OPEN = 1;
  static instances: MockWebSocket[] = [];
  static throwOnConstruct: Error | null = null;

  readyState = 0;
  sent: string[] = [];
  closed = false;
  onopen: (() => void) | null = null;
  onclose: ((ev?: CloseEvent) => void) | null = null;
  onmessage: ((e: MessageEvent) => void) | null = null;

  constructor(readonly url: string) {
    if (MockWebSocket.throwOnConstruct) {
      throw MockWebSocket.throwOnConstruct;
    }
    MockWebSocket.instances.push(this);
  }

  send(data: string): void {
    this.sent.push(data);
  }

  close(): void {
    this.closed = true;
    this.readyState = 3;
  }

  open(): void {
    this.readyState = MockWebSocket.OPEN;
    this.onopen?.();
  }

  closeWithCode(code: number, reason = ''): void {
    this.readyState = 3;
    this.onclose?.(new CloseEvent('close', { code, reason }));
  }

  push(data: unknown): void {
    this.onmessage?.({
      data: typeof data === 'string' ? data : JSON.stringify(data),
    } as MessageEvent);
  }
}

class MockEventSource {
  static instances: MockEventSource[] = [];
  readyState = 1;
  closed = false;
  onerror: ((ev: Event) => void) | null = null;
  listeners = new Map<string, (e: Event) => void>();

  constructor(readonly url: string) {
    MockEventSource.instances.push(this);
  }

  addEventListener(name: string, cb: (e: Event) => void): void {
    this.listeners.set(name, cb);
  }

  close(): void {
    this.closed = true;
    this.readyState = 2;
  }

  triggerError(props: { status?: number; code?: number; readyState?: number } = {}): void {
    if (props.readyState !== undefined) {
      this.readyState = props.readyState;
    }
    const ev = Object.assign(new Event('error'), props);
    this.onerror?.(ev);
  }
}

function setOnline(online: boolean): void {
  Object.defineProperty(window.navigator, 'onLine', {
    configurable: true,
    value: online,
  });
}

function setVisibility(state: DocumentVisibilityState): void {
  Object.defineProperty(document, 'visibilityState', {
    configurable: true,
    value: state,
  });
}

describe('KAN-865 RealtimeClient transport resilience, watchdogs, and recovery', () => {
  let client: RealtimeClient;
  let warnSpy: ReturnType<typeof vi.spyOn>;

  beforeEach(() => {
    vi.useFakeTimers();
    MockWebSocket.instances = [];
    MockWebSocket.throwOnConstruct = null;
    MockEventSource.instances = [];
    vi.stubGlobal('WebSocket', MockWebSocket);
    vi.stubGlobal('EventSource', MockEventSource);
    setOnline(true);
    setVisibility('visible');
    warnSpy = vi.spyOn(console, 'warn').mockImplementation(() => undefined);
    client = new RealtimeClient({
      random: () => 0.5,
      session: { authenticated: true, mfa_pending: false, principal_id: 'prin-1' },
    });
  });

  afterEach(() => {
    client.close();
    setOnline(true);
    setVisibility('visible');
    vi.useRealTimers();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it('treats WS 4403 and 1008 as transport failures toward 3-failure SSE fallback with diagnostic warning, while 4401 latches permanent closed', () => {
    const diagnostics: (string | null)[] = [];
    const offDiag = client.onDiagnosticChange((d) => diagnostics.push(d));

    client.connect();
    expect(client.state).toBe('connecting');

    // 1st failure: 4403 origin mismatch -> reconnecting, not closed
    MockWebSocket.instances.at(-1)?.closeWithCode(4403, 'ORIGIN_MISMATCH');
    expect(client.state).toBe('reconnecting');
    expect(client.isReconnectScheduled()).toBe(true);
    expect(client.lastDiagnostic).toContain('4403');
    expect(warnSpy).toHaveBeenCalledWith(expect.stringContaining('4403'));

    // 2nd failure: 1008 policy violation -> reconnecting
    vi.runOnlyPendingTimers();
    MockWebSocket.instances.at(-1)?.closeWithCode(1008, 'POLICY_VIOLATION');
    expect(client.state).toBe('reconnecting');
    expect(client.lastDiagnostic).toContain('1008');
    expect(warnSpy).toHaveBeenCalledWith(expect.stringContaining('1008'));

    // 3rd failure: 4403 -> transitions cleanly to sse-fallback
    vi.runOnlyPendingTimers();
    MockWebSocket.instances.at(-1)?.closeWithCode(4403, 'ORIGIN_MISMATCH');
    expect(client.state).toBe('sse-fallback');
    expect(MockEventSource.instances).toHaveLength(1);
    expect(client.lastDiagnostic).toContain('4403');

    // Probe receiving 4403 stays on SSE and updates diagnostic
    vi.advanceTimersByTime(WS_PROBE_INTERVAL_MS);
    MockWebSocket.instances.at(-1)?.closeWithCode(4403, 'ORIGIN_MISMATCH');
    expect(client.state).toBe('sse-fallback');

    // Probe receiving 1008 stays on SSE and updates diagnostic
    vi.advanceTimersByTime(WS_PROBE_INTERVAL_MS);
    MockWebSocket.instances.at(-1)?.closeWithCode(1008, 'POLICY');
    expect(client.state).toBe('sse-fallback');

    // Successful probe clears diagnostic and restores open WS
    vi.advanceTimersByTime(WS_PROBE_INTERVAL_MS);
    MockWebSocket.instances.at(-1)?.open();
    expect(client.state).toBe('open');
    expect(client.lastDiagnostic).toBeNull();
    expect(diagnostics.at(-1)).toBeNull();

    // Genuine 4401 closes permanently without SSE fallback or online recovery
    MockWebSocket.instances.at(-1)?.closeWithCode(4401, 'UNAUTHENTICATED');
    expect(client.state).toBe('closed');
    expect(client.isAuthRevoked()).toBe(true);
    const countAfter4401 = MockWebSocket.instances.length;
    window.dispatchEvent(new Event('online'));
    vi.runAllTimers();
    expect(MockWebSocket.instances.length).toBe(countAfter4401);
    expect(client.state).toBe('closed');

    // Healthy setSession recovery clears authRevoked and reconnects; pre-open 1006 logs diagnostic
    client.setSession({ authenticated: true, mfa_pending: false, principal_id: 'prin-1' });
    expect(client.isAuthRevoked()).toBe(false);
    expect(client.state).toBe('connecting');
    MockWebSocket.instances.at(-1)?.closeWithCode(1006);
    expect(client.state).toBe('reconnecting');
    expect(client.lastDiagnostic).toContain('1006');
    expect(warnSpy).toHaveBeenCalledWith(expect.stringContaining('1006'));
    offDiag();
  });

  it('triggers heartbeat watchdog reconnect after 60s silence and resets timer on every received frame', () => {
    client.connect();
    const sock = MockWebSocket.instances.at(-1);
    sock?.open();
    expect(client.state).toBe('open');

    // Receiving ping at 25s and 50s resets the 60s watchdog each time
    vi.advanceTimersByTime(25_000);
    sock?.push({ type: 'ping' });
    expect(client.state).toBe('open');

    vi.advanceTimersByTime(50_000);
    expect(client.state).toBe('open');
    sock?.push({ type: 'subscribe_ack', req_id: 'c1', channels: [] });

    // Advance 59s -> still open; cross 60s threshold -> watchdog triggers reconnect
    vi.advanceTimersByTime(WS_HEARTBEAT_TIMEOUT_MS - 1000);
    expect(client.state).toBe('open');

    vi.advanceTimersByTime(1000);
    expect(sock?.closed).toBe(true);
    expect(client.state).toBe('reconnecting');
    expect(client.lastDiagnostic).toContain('60s silence');
    expect(warnSpy).toHaveBeenCalledWith(expect.stringContaining('heartbeat timeout'));
  });

  it('handles SSE onerror with backoff recovery and closes permanently on SSE auth failure', async () => {
    client.connect();
    for (let i = 0; i < WS_FAILURES_BEFORE_SSE; i += 1) {
      MockWebSocket.instances.at(-1)?.closeWithCode(1006);
      if (i < WS_FAILURES_BEFORE_SSE - 1) {
        vi.runOnlyPendingTimers();
      }
    }
    expect(client.state).toBe('sse-fallback');
    const source1 = MockEventSource.instances.at(-1);
    expect(source1).toBeDefined();

    // Transient SSE stream error transitions to reconnecting with backoff
    source1?.triggerError();
    expect(source1?.closed).toBe(true);
    expect(client.state).toBe('reconnecting');
    expect(client.isReconnectScheduled()).toBe(true);

    // Backoff timer fires and retries WS -> fails -> returns to sse-fallback
    const wsCountBeforeRetry = MockWebSocket.instances.length;
    vi.runOnlyPendingTimers();
    expect(MockWebSocket.instances.length).toBe(wsCountBeforeRetry + 1);
    MockWebSocket.instances.at(-1)?.closeWithCode(1006);
    expect(client.state).toBe('sse-fallback');

    // SSE error with readyState === 2 (CLOSED) probes /api/v1/auth/session -> 401 closes permanently
    const fetchMock = vi.fn().mockResolvedValue(new Response('{}', { status: 401 }));
    vi.stubGlobal('fetch', fetchMock);
    const source2 = MockEventSource.instances.at(-1);
    source2?.triggerError({ readyState: 2 });
    await vi.runOnlyPendingTimersAsync();
    expect(fetchMock).toHaveBeenCalledWith('/api/v1/auth/session', expect.any(Object));
    expect(client.state).toBe('closed');
    expect(client.isAuthRevoked()).toBe(true);
  });

  it('catches synchronous SecurityError on new WebSocket() and transitions cleanly to SSE fallback', () => {
    const secErr = new Error('Refused to connect to ws:// due to CSP');
    secErr.name = 'SecurityError';
    MockWebSocket.throwOnConstruct = secErr;

    client.connect();
    // Failure 1 -> reconnecting (not hung in connecting!)
    expect(client.state).toBe('reconnecting');
    expect(client.lastDiagnostic).toContain('SecurityError');

    // Failure 2 -> reconnecting
    vi.runOnlyPendingTimers();
    expect(client.state).toBe('reconnecting');

    // Failure 3 -> sse-fallback
    vi.runOnlyPendingTimers();
    expect(client.state).toBe('sse-fallback');
    expect(MockEventSource.instances).toHaveLength(1);

    // Probe also catches SecurityError safely without throwing
    vi.advanceTimersByTime(WS_PROBE_INTERVAL_MS);
    expect(client.state).toBe('sse-fallback');
  });

  it('pauses cleanly when offline and recovers automatically on online and visibilitychange without reload', () => {
    client.connect();
    MockWebSocket.instances.at(-1)?.open();
    expect(client.state).toBe('open');

    // Network drops offline -> recoverable closed with zero timers
    setOnline(false);
    window.dispatchEvent(new Event('offline'));
    expect(client.state).toBe('closed');
    expect(client.isAuthRevoked()).toBe(false);
    expect(client.isReconnectScheduled()).toBe(false);
    expect(vi.getTimerCount()).toBe(0);

    // Regain network -> online event triggers reconnecting -> open
    const wsCountOffline = MockWebSocket.instances.length;
    setOnline(true);
    window.dispatchEvent(new Event('online'));
    expect(client.state).toBe('reconnecting');
    expect(client.isReconnectScheduled()).toBe(true);
    vi.runOnlyPendingTimers();
    expect(MockWebSocket.instances.length).toBe(wsCountOffline + 1);
    MockWebSocket.instances.at(-1)?.open();
    expect(client.state).toBe('open');

    // Hidden -> offline pause -> visible recovery via visibilitychange
    setOnline(false);
    window.dispatchEvent(new Event('offline'));
    expect(client.state).toBe('closed');

    setOnline(true);
    setVisibility('hidden');
    document.dispatchEvent(new Event('visibilitychange'));
    expect(client.state).toBe('closed');

    setVisibility('visible');
    document.dispatchEvent(new Event('visibilitychange'));
    expect(client.state).toBe('reconnecting');
    vi.runOnlyPendingTimers();
    MockWebSocket.instances.at(-1)?.open();
    expect(client.state).toBe('open');

    // connect() while offline pauses cleanly in closed and recovers on online
    client.close();
    setOnline(false);
    client.connect();
    expect(client.state).toBe('closed');
    setOnline(true);
    window.dispatchEvent(new Event('online'));
    expect(client.state).toBe('reconnecting');
    client.recover();
    vi.runOnlyPendingTimers();
    MockWebSocket.instances.at(-1)?.open();
    expect(client.state).toBe('open');

    // recover() is a no-op while already open or when offline
    client.recover();
    expect(client.state).toBe('open');
    setOnline(false);
    window.dispatchEvent(new Event('offline'));
    window.dispatchEvent(new Event('offline'));
    expect(client.state).toBe('closed');
    client.recover();
    expect(client.state).toBe('closed');
    setOnline(true);
    window.dispatchEvent(new Event('online'));
    vi.runOnlyPendingTimers();
    MockWebSocket.instances.at(-1)?.open();
    expect(client.state).toBe('open');
  });

  it('ignores stale socket/probe events and guards against SecurityError during probeWebSocket', async () => {
    client.connect();
    const sock1 = MockWebSocket.instances.at(-1);
    client.reconnect();
    const sock2 = MockWebSocket.instances.at(-1);
    sock1?.open();
    sock1?.push({ type: 'ping' });
    sock1?.closeWithCode(1006);
    expect(client.state).toBe('connecting');

    sock2?.open();
    expect(client.state).toBe('open');

    for (let i = 0; i < WS_FAILURES_BEFORE_SSE; i += 1) {
      MockWebSocket.instances.at(-1)?.closeWithCode(1006);
      if (i < WS_FAILURES_BEFORE_SSE - 1) {
        vi.runOnlyPendingTimers();
      }
    }
    expect(client.state).toBe('sse-fallback');
    MockWebSocket.throwOnConstruct = new Error('CSP probe block');
    vi.advanceTimersByTime(WS_PROBE_INTERVAL_MS);
    expect(client.state).toBe('sse-fallback');
    MockWebSocket.throwOnConstruct = null;

    vi.stubGlobal('fetch', vi.fn().mockResolvedValueOnce(new Response('{}', { status: 500 })));
    MockEventSource.instances.at(-1)?.triggerError({ readyState: 2 });
    await vi.runOnlyPendingTimersAsync();
    MockWebSocket.instances.at(-1)?.closeWithCode(1006);
    expect(client.state).toBe('sse-fallback');

    vi.advanceTimersByTime(WS_PROBE_INTERVAL_MS);
    const probe1 = MockWebSocket.instances.at(-1);
    client.reconnect();
    MockWebSocket.instances.at(-1)?.open();
    probe1?.open();
    expect(client.state).toBe('open');

    for (let i = 0; i < WS_FAILURES_BEFORE_SSE; i += 1) {
      MockWebSocket.instances.at(-1)?.closeWithCode(1006);
      if (i < WS_FAILURES_BEFORE_SSE - 1) {
        vi.runOnlyPendingTimers();
      }
    }
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValueOnce(
        new Response(JSON.stringify({ authenticated: true, mfa_pending: true }), { status: 200 }),
      ),
    );
    MockEventSource.instances.at(-1)?.triggerError({ readyState: 2 });
    await vi.runOnlyPendingTimersAsync();
    expect(client.state).toBe('closed');
    expect(client.isAuthRevoked()).toBe(true);
  });

  it('probes WebSocket opportunistically on online/visibilitychange from sse-fallback and handles probe 4401 & SSE unauthenticated JSON', async () => {
    client.connect();
    for (let i = 0; i < WS_FAILURES_BEFORE_SSE; i += 1) {
      MockWebSocket.instances.at(-1)?.closeWithCode(1006);
      if (i < WS_FAILURES_BEFORE_SSE - 1) {
        vi.runOnlyPendingTimers();
      }
    }
    expect(client.state).toBe('sse-fallback');

    const countBeforeProbe = MockWebSocket.instances.length;
    window.dispatchEvent(new Event('online'));
    expect(MockWebSocket.instances.length).toBe(countBeforeProbe + 1);
    MockWebSocket.instances.at(-1)?.closeWithCode(4401);
    expect(client.state).toBe('closed');
    expect(client.isAuthRevoked()).toBe(true);

    client.setSession({ authenticated: true, mfa_pending: false, principal_id: 'prin-1' });
    for (let i = 0; i < WS_FAILURES_BEFORE_SSE; i += 1) {
      MockWebSocket.instances.at(-1)?.closeWithCode(1006);
      if (i < WS_FAILURES_BEFORE_SSE - 1) {
        vi.runOnlyPendingTimers();
      }
    }
    expect(client.state).toBe('sse-fallback');

    vi.stubGlobal('fetch', vi.fn().mockRejectedValueOnce(new Error('offline')));
    MockEventSource.instances.at(-1)?.triggerError({ readyState: 2 });
    await vi.runOnlyPendingTimersAsync();
    MockWebSocket.instances.at(-1)?.closeWithCode(1006);
    expect(client.state).toBe('sse-fallback');

    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValueOnce(
        new Response(JSON.stringify({ authenticated: false, mfa_pending: false }), { status: 200 }),
      ),
    );
    MockEventSource.instances.at(-1)?.triggerError({ readyState: 2 });
    await vi.runOnlyPendingTimersAsync();
    expect(client.state).toBe('closed');
    expect(client.isAuthRevoked()).toBe(true);
  });

  it('handles non-SecurityError WebSocket constructor errors, SSE 401 status events, and SSE onerror while offline', () => {
    MockWebSocket.throwOnConstruct = new Error('Generic WS error');
    client.connect();
    expect(client.state).toBe('reconnecting');
    expect(client.lastDiagnostic).toContain('construction failed');

    setOnline(false);
    vi.runOnlyPendingTimers();
    expect(client.state).toBe('closed');

    setOnline(true);
    MockWebSocket.throwOnConstruct = null;
    client.connect();
    for (let i = 0; i < WS_FAILURES_BEFORE_SSE; i += 1) {
      MockWebSocket.instances.at(-1)?.closeWithCode(1006);
      if (i < WS_FAILURES_BEFORE_SSE - 1) {
        vi.runOnlyPendingTimers();
      }
    }
    expect(client.state).toBe('sse-fallback');
    setOnline(false);
    MockEventSource.instances.at(-1)?.triggerError();
    expect(client.state).toBe('closed');
    expect(client.isAuthRevoked()).toBe(false);

    setOnline(true);
    window.dispatchEvent(new Event('online'));
    for (let i = 0; i < WS_FAILURES_BEFORE_SSE; i += 1) {
      vi.runOnlyPendingTimers();
      MockWebSocket.instances.at(-1)?.closeWithCode(1006);
    }
    expect(client.state).toBe('sse-fallback');
    MockEventSource.instances.at(-1)?.triggerError({ status: 401 });
    expect(client.state).toBe('closed');
    expect(client.isAuthRevoked()).toBe(true);
  });
});

describe('KAN-919 bindQueryInvalidation topic routing, objectLinks, and kb:issue-updated detail', () => {
  let client: RealtimeClient;
  let queryClient: QueryClient;
  let dispatched: IssueUpdatedEventDetail[];
  let listener: (e: Event) => void;
  let unbind: () => void;

  beforeEach(() => {
    client = new RealtimeClient();
    queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    dispatched = [];
    listener = (e: Event) => {
      dispatched.push((e as CustomEvent<IssueUpdatedEventDetail>).detail);
    };
    window.addEventListener('kb:issue-updated', listener);
    unbind = bindQueryInvalidation(client, queryClient);
  });

  afterEach(() => {
    unbind();
    window.removeEventListener('kb:issue-updated', listener);
    queryClient.clear();
    vi.restoreAllMocks();
  });

  it('registers comment, link, and workflow.gate.* topics in SSE_EVENT_NAMES', () => {
    for (const topic of [
      'comment.created',
      'comment.updated',
      'comment.deleted',
      'link.created',
      'link.deleted',
      'workflow.gate.pending',
      'workflow.gate.approved',
      'workflow.gate.rejected',
      'workflow.gate.timed_out',
      'workflow.gate.cancelled',
      'issue.transitioned',
      'issue.transition_rejected',
    ]) {
      expect(SSE_EVENT_NAMES).toContain(topic);
    }
  });

  it('dispatches normalized kb:issue-updated on comment.created, workflow.gate.*, link.created, and issue.transitioned', () => {
    const invalidateSpy = vi.spyOn(queryClient, 'invalidateQueries').mockResolvedValue();

    const cases: {
      id: string;
      type: string;
      payload: Record<string, unknown>;
      expectedActivityType: string | undefined;
    }[] = [
      {
        id: 'evt-comment',
        type: 'comment.created',
        payload: {
          issue_key: 'KAN-10',
          project_key: 'KAN',
          comment_id: 'cmt-1',
          activity_event_type: 'COMMENT_CREATED',
          actor_label: '@maya',
        },
        expectedActivityType: 'COMMENT_CREATED',
      },
      {
        id: 'evt-gate-pending',
        type: 'workflow.gate.pending',
        payload: {
          issue_key: 'KAN-10',
          project_key: 'KAN',
          execution_id: 'ex-1',
          activity_event_type: 'GATE_PENDING',
          to_state_id: 'st-review',
          to_state_name: 'In Review',
          actor_label: '@maya',
        },
        expectedActivityType: 'GATE_PENDING',
      },
      {
        id: 'evt-gate-approved',
        type: 'workflow.gate.approved',
        payload: {
          issue_key: 'KAN-10',
          project_key: 'KAN',
          execution_id: 'ex-1',
          activity_event_type: 'GATE_APPROVED',
          to_state_id: 'st-done',
          to_state_name: 'Done',
          actor_label: 'reality-checker',
        },
        expectedActivityType: 'GATE_APPROVED',
      },
      {
        id: 'evt-gate-rejected',
        type: 'workflow.gate.rejected',
        payload: {
          issue_key: 'KAN-10',
          project_key: 'KAN',
          execution_id: 'ex-2',
          activity_event_type: 'GATE_REJECTED',
          to_state_id: 'st-done',
          to_state_name: 'Done',
          actor_label: 'reality-checker',
        },
        expectedActivityType: 'GATE_REJECTED',
      },
      {
        id: 'evt-link-created',
        type: 'link.created',
        payload: {
          issue_key: 'KAN-10',
          source_key: 'KAN-10',
          target_key: 'KAN-11',
          project_key: 'KAN',
          activity_event_type: 'LINK_CREATED',
          actor_label: '@maya',
        },
        expectedActivityType: 'LINK_CREATED',
      },
      {
        id: 'evt-transitioned',
        type: 'issue.transitioned',
        payload: {
          issue_key: 'KAN-10',
          project_key: 'KAN',
          activity_event_type: 'ISSUE_STATE_CHANGED',
          to_state_id: 'st-done',
          to_state_name: 'Done',
          actor_label: '@maya',
        },
        expectedActivityType: 'ISSUE_STATE_CHANGED',
      },
    ];

    for (const tc of cases) {
      client.simulateEvent({
        id: tc.id,
        channel: 'project:KAN',
        type: tc.type,
        payload: tc.payload,
      });
    }

    expect(dispatched).toHaveLength(cases.length);
    for (let i = 0; i < cases.length; i += 1) {
      const tc = cases[i];
      const detail = dispatched[i];
      expect(tc).toBeDefined();
      expect(detail).toBeDefined();
      if (!tc || !detail) {
        continue;
      }
      expect(detail.issue_key).toBe('KAN-10');
      expect(detail.project_key).toBe('KAN');
      expect(detail.topic).toBe(tc.type);
      expect(detail.activity_event_type).toBe(tc.expectedActivityType);
      expect(detail.actor_label).toBe(tc.payload.actor_label);
      if (tc.payload.to_state_id) {
        expect(detail.to_state_id).toBe(tc.payload.to_state_id);
        expect(detail.to_state_name).toBe(tc.payload.to_state_name);
      }
    }

    // link.created invalidated objectLinks for both source and target keys
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: qk.objectLinks('KAN-10') });
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: qk.objectLinks('KAN-11') });

    // issue.updated carrying LINK_DELETED also invalidates qk.objectLinks
    invalidateSpy.mockClear();
    client.simulateEvent({
      id: 'evt-issue-link-del',
      channel: 'project:KAN',
      type: 'issue.updated',
      payload: {
        issue_key: 'KAN-10',
        target_key: 'KAN-12',
        activity_event_type: 'LINK_DELETED',
      },
    });
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: qk.objectLinks('KAN-10') });
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: qk.objectLinks('KAN-12') });
    expect(dispatched.at(-1)?.project_key).toBe('KAN');
    expect(dispatched.at(-1)?.topic).toBe('issue.updated');

    // link.deleted with source_key/target_key only and predicate coverage
    invalidateSpy.mockClear();
    client.simulateEvent({
      id: 'evt-link-del-only',
      channel: 'project:KAN',
      type: 'link.deleted',
      payload: {
        source_key: 'KAN-10',
        target_key: 'KAN-11',
      },
    });
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: qk.objectLinks('KAN-10') });
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: qk.objectLinks('KAN-11') });
    const actCall = invalidateSpy.mock.calls.find(
      (c) => typeof c[0] === 'object' && 'predicate' in c[0],
    )?.[0] as { predicate: (q: { queryKey: unknown[] }) => boolean } | undefined;
    expect(actCall?.predicate({ queryKey: ['activity', 'KAN-10'] })).toBe(true);
    expect(actCall?.predicate({ queryKey: ['activity', undefined] })).toBe(true);
    expect(actCall?.predicate({ queryKey: ['activity', 'OTHER-1'] })).toBe(false);

    // Non-hyphen issue_key without project_key leaves derived project_key undefined
    client.simulateEvent({
      id: 'evt-no-hyphen',
      channel: 'project:KAN',
      type: 'issue.updated',
      payload: { issue_key: 'NOHYPHEN' },
    });
    expect(dispatched.at(-1)?.project_key).toBeUndefined();
  });
});
