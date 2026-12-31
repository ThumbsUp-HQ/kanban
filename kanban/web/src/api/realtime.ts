/**
 * Resilient realtime client: WebSocket with SSE `Last-Event-ID` fallback (KB-P3-16, KB-P3-33).
 *
 * Wire contract (server: kanban/api/ws.py, kanban/api/sse.py):
 *   client -> server: `{op:'subscribe', req_id, channels, last_event_id?}`, `{op:'unsubscribe', ...}`, `{op:'pong'}`
 *   server -> client: `{type:'event', topic, channel, event_id, object_id, payload}` plus control frames
 *   (`subscribe_ack`, `subscribe_error`, `channel.revoked`, `resync_required`, `server.draining`, `ping`).
 * The ticket envelope `{id, channel, type, payload}` is accepted as well.
 * Failure modes: invalid/oversize events are dropped and counted in `droppedEvents`; never eval.
 */

import { useEffect } from 'react';
import type { QueryClient } from '@tanstack/react-query';
import { safeJsonParse } from '../utils/safeJson.ts';
import { qk } from './queryKeys.ts';
import type { RealtimeState } from './RealtimeStatus.tsx';

export interface RealtimeEvent {
  id: string;
  channel: string;
  type: string;
  payload: Record<string, unknown>;
}

export type RealtimeEventHandler = (evt: RealtimeEvent) => void;
export type StateChangeHandler = (state: RealtimeState) => void;
export type DiagnosticChangeHandler = (diagnostic: string | null) => void;

export const MAX_EVENT_BYTES = 256 * 1024;
export const MAX_EVENT_ID_LENGTH = 128;
export const DEDUP_CAPACITY = 1000;
export const WS_FAILURES_BEFORE_SSE = 3;
export const WS_PROBE_INTERVAL_MS = 60000;
export const WS_HEARTBEAT_TIMEOUT_MS = 60000;
const MAX_BACKOFF_MS = 15000;
const BASE_BACKOFF_MS = 500;

/** SSE delivers server events under their topic name; EventSource needs explicit listeners. */
export const SSE_EVENT_NAMES: readonly string[] = [
  'message',
  'resync_required',
  'channel.revoked',
  'server.draining',
  'issue.created',
  'issue.updated',
  'issue.transitioned',
  'issue.transition_rejected',
  'issue.moved',
  'issue.deleted',
  'column.rebalanced',
  'comment.created',
  'comment.updated',
  'comment.deleted',
  'link.created',
  'link.deleted',
  'sticky.created',
  'sticky.updated',
  'sticky.promoted',
  'sticky.deleted',
  'workflow.gate.dispatch',
  'workflow.gate.pending',
  'workflow.gate.approved',
  'workflow.gate.rejected',
  'workflow.gate.timed_out',
  'workflow.gate.cancelled',
  'workflow.gate.vetoed',
  'workflow.gate.started',
  'workflow.gate.completed',
  'workflow.gate.failed',
  'gate.updated',
  'gate.pending',
  'gate.approved',
  'gate.rejected',
  'gate.timed_out',
  'gate.cancelled',
  'gate.vetoed',
  'gate.failed',
  'notification.created',
  'notification.read',
  'notification.read_all',
  'notification.achievement_unlocked',
];

function wsUrl(customPath = '/ws'): string {
  const scheme = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
  return `${scheme}//${window.location.host}${customPath}`;
}

export function sseUrl(channels: readonly string[], lastEventId?: string): string {
  const url = new URL('/sse', window.location.origin);
  url.searchParams.set('channels', channels.join(','));
  if (lastEventId !== undefined && lastEventId.length > 0) {
    url.searchParams.set('last_event_id', lastEventId);
  }
  return url.toString();
}

/** Full-jitter delay: random(0, min(15000, 500 * 2^attempt)). */
export function backoffDelay(attempt: number, random: () => number): number {
  const cap = Math.min(MAX_BACKOFF_MS, BASE_BACKOFF_MS * 2 ** attempt);
  return Math.floor(random() * cap);
}

function asRecord(value: unknown): Record<string, unknown> | null {
  return value !== null && typeof value === 'object' && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

/**
 * Strips CR/LF line breaks and non-printable ASCII control characters before logging
 * untrusted network fields to prevent log injection.
 */
export function sanitizeLogField(value: string): string {
  const chars: string[] = [];
  for (let i = 0; i < value.length; i += 1) {
    const code = value.charCodeAt(i);
    if (code === 0x0a || code === 0x0d) {
      chars.push(' ');
    } else if (code >= 0x20 && code <= 0x7e) {
      chars.push(String.fromCharCode(code));
    }
  }
  return chars.join('');
}

export interface RealtimeSessionState {
  authenticated?: boolean;
  mfa_pending?: boolean;
  principal_id?: string;
  workspace_id?: string;
  [key: string]: unknown;
}

export interface RealtimeClientOptions {
  random?: () => number;
  wsPath?: string;
  session?: RealtimeSessionState | null;
}

export class RealtimeClient {
  state: RealtimeState = 'closed';
  droppedEvents = 0;
  lastEventId: string | undefined;
  lastDiagnostic: string | null = null;

  private ws: WebSocket | null = null;
  private probe: WebSocket | null = null;
  private sse: EventSource | null = null;
  private session: RealtimeSessionState | null = null;
  private attempt = 0;
  private failures = 0;
  private reqCounter = 0;
  private authRevoked = false;
  private permanentlyClosed = false;
  private lifecycleBound = false;
  private reconnectTimer: ReturnType<typeof setTimeout> | null = null;
  private probeTimer: ReturnType<typeof setInterval> | null = null;
  private heartbeatTimer: ReturnType<typeof setTimeout> | null = null;
  private readonly subscriptions = new Map<string, Set<RealtimeEventHandler>>();
  private readonly stateListeners = new Set<StateChangeHandler>();
  private readonly diagnosticListeners = new Set<DiagnosticChangeHandler>();
  private readonly eventListeners = new Set<RealtimeEventHandler>();
  private readonly seen = new Set<string>();
  private readonly random: () => number;
  readonly wsPath: string;

  private triggerLifecycleRecovery(): void {
    if (!this.isNavigatorOnline() || !this.isSessionAllowed() || this.authRevoked || this.permanentlyClosed) {
      return;
    }
    if (this.state === 'sse-fallback') {
      this.probeWebSocket();
      return;
    }
    if (this.state === 'closed' || this.state === 'reconnecting') {
      this.recover();
    }
  }

  private readonly handleOnline = (): void => {
    this.triggerLifecycleRecovery();
  };

  private readonly handleOffline = (): void => {
    if (this.state !== 'closed' && !this.authRevoked && !this.permanentlyClosed) {
      this.enterOfflinePause();
    }
  };

  private readonly handleVisibilityChange = (): void => {
    if (typeof document !== 'undefined' && document.visibilityState === 'visible') {
      this.triggerLifecycleRecovery();
    }
  };

  constructor(options: RealtimeClientOptions = {}) {
    this.random = options.random ?? Math.random;
    this.wsPath = options.wsPath ?? '/ws';
    if (options.session !== undefined) {
      this.session = options.session;
    }
  }

  setSession(
    session: RealtimeSessionState | null,
    options: { autoConnect?: boolean } = {},
  ): void {
    const shouldAutoConnect = options.autoConnect ?? true;
    const prevAllowed = this.isSessionAllowed();
    const prevWs = this.session?.workspace_id;
    this.session = session;
    const nextAllowed = this.isSessionAllowed();
    const nextWs = session?.workspace_id;

    if (!nextAllowed) {
      this.authRevoked = true;
      this.permanentlyClosed = true;
      if (prevAllowed || this.state !== 'closed') {
        this.close();
      }
      return;
    }

    this.authRevoked = false;
    this.permanentlyClosed = false;

    if (!prevAllowed) {
      if (shouldAutoConnect && this.state === 'closed') {
        this.connect();
      }
      return;
    }

    if (prevWs !== undefined && nextWs !== undefined && prevWs !== nextWs) {
      if (shouldAutoConnect || this.state !== 'closed') {
        this.reconnect();
      }
      return;
    }

    if (shouldAutoConnect && this.state === 'closed') {
      this.connect();
    }
  }

  reconnect(): void {
    this.close();
    this.connect();
  }

  /** Recovers from a transient offline/closed or backed-off state with jittered backoff. */
  recover(): void {
    if (!this.isSessionAllowed() || this.authRevoked || !this.isNavigatorOnline()) {
      return;
    }
    if (this.state === 'open' || this.state === 'connecting') {
      return;
    }
    this.permanentlyClosed = false;
    this.bindLifecycleListeners();
    this.failures = 0;
    this.attempt = 0;
    this.scheduleReconnect();
  }

  getSession(): RealtimeSessionState | null {
    return this.session;
  }

  isSessionAllowed(): boolean {
    return (
      this.session !== null &&
      this.session.authenticated === true &&
      this.session.mfa_pending !== true
    );
  }

  isAuthRevoked(): boolean {
    return this.authRevoked;
  }

  isReconnectScheduled(): boolean {
    return this.reconnectTimer !== null || this.state === 'reconnecting';
  }

  onStateChange(cb: StateChangeHandler): () => void {
    this.stateListeners.add(cb);
    return () => {
      this.stateListeners.delete(cb);
    };
  }

  onDiagnosticChange(cb: DiagnosticChangeHandler): () => void {
    this.diagnosticListeners.add(cb);
    return () => {
      this.diagnosticListeners.delete(cb);
    };
  }

  /** Receives every accepted event regardless of channel (used by cache invalidation). */
  onEvent(cb: RealtimeEventHandler): () => void {
    this.eventListeners.add(cb);
    return () => {
      this.eventListeners.delete(cb);
    };
  }

  connect(): void {
    if (!this.isSessionAllowed()) {
      return;
    }
    this.authRevoked = false;
    this.permanentlyClosed = false;
    this.bindLifecycleListeners();
    this.clearTimers();
    if (!this.isNavigatorOnline()) {
      this.setState('closed');
      return;
    }
    this.setState('connecting');
    this.openWebSocket();
  }

  close(): void {
    this.permanentlyClosed = true;
    this.unbindLifecycleListeners();
    this.clearTimers();
    this.closeProbe();
    this.closeSse();
    if (this.ws) {
      const socket = this.ws;
      this.ws = null;
      socket.close();
    }
    this.setState('closed');
  }

  subscribe(channel: string, handler: RealtimeEventHandler): () => void {
    let handlers = this.subscriptions.get(channel);
    if (!handlers) {
      handlers = new Set();
      this.subscriptions.set(channel, handlers);
      this.sendSubscribe([channel]);
      if (this.state === 'sse-fallback') {
        this.startSseFallback();
      }
    }
    handlers.add(handler);
    return () => {
      const current = this.subscriptions.get(channel);
      if (!current) {
        return;
      }
      current.delete(handler);
      if (current.size === 0) {
        this.subscriptions.delete(channel);
        this.sendFrame({ op: 'unsubscribe', req_id: this.nextReqId(), channels: [channel] });
        if (this.state === 'sse-fallback') {
          this.startSseFallback();
        }
      }
    };
  }

  private setState(next: RealtimeState): void {
    if (this.state === next) {
      return;
    }
    this.state = next;
    for (const listener of this.stateListeners) {
      listener(next);
    }
  }

  private setDiagnostic(next: string | null): void {
    if (this.lastDiagnostic === next) {
      return;
    }
    this.lastDiagnostic = next;
    for (const listener of this.diagnosticListeners) {
      listener(next);
    }
  }

  private isNavigatorOnline(): boolean {
    return typeof navigator === 'undefined' || navigator.onLine;
  }

  private bindLifecycleListeners(): void {
    if (this.lifecycleBound) {
      return;
    }
    if (typeof window !== 'undefined') {
      window.addEventListener('online', this.handleOnline);
      window.addEventListener('offline', this.handleOffline);
    }
    if (typeof document !== 'undefined') {
      document.addEventListener('visibilitychange', this.handleVisibilityChange);
    }
    this.lifecycleBound = true;
  }

  private unbindLifecycleListeners(): void {
    if (!this.lifecycleBound) {
      return;
    }
    if (typeof window !== 'undefined') {
      window.removeEventListener('online', this.handleOnline);
      window.removeEventListener('offline', this.handleOffline);
    }
    if (typeof document !== 'undefined') {
      document.removeEventListener('visibilitychange', this.handleVisibilityChange);
    }
    this.lifecycleBound = false;
  }

  private enterOfflinePause(): void {
    this.clearTimers();
    this.closeProbe();
    this.closeSse();
    if (this.ws) {
      const socket = this.ws;
      this.ws = null;
      socket.close();
    }
    this.setState('closed');
  }

  private nextReqId(): string {
    this.reqCounter += 1;
    return `c${String(this.reqCounter)}`;
  }

  private sendFrame(frame: Record<string, unknown>): void {
    if (this.ws?.readyState === WebSocket.OPEN) {
      this.ws.send(JSON.stringify(frame));
    }
  }

  private sendSubscribe(channels: string[]): void {
    if (channels.length === 0) {
      return;
    }
    const frame: Record<string, unknown> = {
      op: 'subscribe',
      req_id: this.nextReqId(),
      channels,
    };
    if (this.lastEventId !== undefined) {
      frame.last_event_id = this.lastEventId;
    }
    this.sendFrame(frame);
  }

  private formatWsPolicyDiagnostic(code: 4403 | 1008, suffix: string): string {
    return code === 4403
      ? `WebSocket origin mismatch (4403): check KB_PUBLIC_URL / KB_EXTRA_PUBLIC_ORIGINS; ${suffix}`
      : `WebSocket policy rejection (1008): check reverse-proxy Origin forwarding; ${suffix}`;
  }

  private attachSocket(socket: WebSocket): void {
    let opened = false;
    const prevOnOpen = socket.onopen;
    socket.onopen = (ev: Event) => {
      opened = true;
      prevOnOpen?.call(socket, ev);
    };
    socket.onmessage = (event: MessageEvent) => {
      if (this.ws !== socket) {
        return;
      }
      this.resetHeartbeatWatchdog();
      if (typeof event.data === 'string') {
        this.handleFrame(event.data);
      } else {
        this.droppedEvents += 1;
      }
    };
    socket.onclose = (event?: CloseEvent) => {
      if (this.ws !== socket) {
        return;
      }
      this.ws = null;
      this.clearHeartbeatWatchdog();
      if (this.state !== 'closed') {
        if (event?.code === 4401 || !this.isSessionAllowed()) {
          this.authRevoked = true;
          this.close();
          return;
        }
        if (event?.code === 4403 || event?.code === 1008) {
          const reason = this.formatWsPolicyDiagnostic(event.code, 'falling back to SSE.');
          console.warn(`[RealtimeClient] ${reason}`);
          this.onWsFailure(reason);
          return;
        }
        if (!opened && event?.code === 1006) {
          const reason =
            'WebSocket handshake rejected (1006): check Origin allowlist / reverse-proxy upgrade; falling back to SSE.';
          console.warn(`[RealtimeClient] ${reason}`);
          this.onWsFailure(reason);
          return;
        }
        this.onWsFailure();
      }
    };
  }

  private openWebSocket(): void {
    /* v8 ignore next 3 */
    if (typeof window === 'undefined' || typeof WebSocket === 'undefined') {
      return;
    }
    let socket: WebSocket;
    try {
      socket = new WebSocket(wsUrl(this.wsPath));
    } catch (err) {
      const reason =
        err instanceof Error && err.name === 'SecurityError'
          ? 'WebSocket blocked by CSP SecurityError; falling back to SSE.'
          : 'WebSocket construction failed; falling back to SSE.';
      console.warn(`[RealtimeClient] ${reason}`, err);
      this.onWsFailure(reason);
      return;
    }
    this.ws = socket;
    this.attachSocket(socket);
    const trackOpen = socket.onopen;
    socket.onopen = (ev: Event) => {
      if (this.ws !== socket) {
        return;
      }
      trackOpen?.call(socket, ev);
      this.attempt = 0;
      this.failures = 0;
      this.setDiagnostic(null);
      this.closeSse();
      this.setState('open');
      this.resetHeartbeatWatchdog();
      this.sendSubscribe([...this.subscriptions.keys()]);
    };
  }

  private onWsFailure(diagnostic?: string): void {
    if (diagnostic !== undefined) {
      this.setDiagnostic(diagnostic);
    }
    if (!this.isSessionAllowed() || this.authRevoked) {
      this.close();
      return;
    }
    if (!this.isNavigatorOnline()) {
      this.enterOfflinePause();
      return;
    }
    this.failures += 1;
    if (this.failures >= WS_FAILURES_BEFORE_SSE) {
      this.startSseFallback();
      return;
    }
    this.scheduleReconnect();
  }

  private scheduleReconnect(): void {
    if (this.reconnectTimer !== null) {
      clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
    const delay = backoffDelay(this.attempt, this.random);
    this.attempt += 1;
    this.reconnectTimer = setTimeout(() => {
      this.reconnectTimer = null;
      if (
        this.state !== 'closed' &&
        this.isSessionAllowed() &&
        !this.authRevoked &&
        !this.permanentlyClosed
      ) {
        if (!this.isNavigatorOnline()) {
          this.enterOfflinePause();
          return;
        }
        this.openWebSocket();
      }
    }, delay);
    if (this.state === 'reconnecting') {
      for (const listener of this.stateListeners) {
        listener('reconnecting');
      }
    } else {
      this.setState('reconnecting');
    }
  }

  private startSseFallback(): void {
    /* v8 ignore next 3 */
    if (typeof window === 'undefined' || typeof EventSource === 'undefined') {
      return;
    }
    this.setState('sse-fallback');
    this.closeSse();
    const source = new EventSource(sseUrl([...this.subscriptions.keys()], this.lastEventId));
    this.sse = source;
    const listener = (event: Event): void => {
      const message = event as MessageEvent;
      if (typeof message.data === 'string') {
        this.handleFrame(message.data, message.type);
      }
    };
    for (const name of SSE_EVENT_NAMES) {
      source.addEventListener(name, listener);
    }
    source.onerror = (event: Event) => {
      if (this.sse !== source || this.state === 'closed') {
        return;
      }
      const errEvt = event as { status?: number; code?: number };
      const errStatus = errEvt.status ?? errEvt.code;
      if (
        !this.isSessionAllowed() ||
        errStatus === 401 ||
        errStatus === 403 ||
        errStatus === 4401
      ) {
        this.authRevoked = true;
        this.close();
        return;
      }
      const closedStream = source.readyState === 2;
      this.closeSse();
      if (!this.isNavigatorOnline()) {
        this.enterOfflinePause();
        return;
      }
      this.scheduleReconnect();
      if (closedStream && typeof fetch === 'function') {
        void this.verifySseAuthOnClosedStream();
      }
    };
    this.probeTimer ??= setInterval(() => {
      this.probeWebSocket();
    }, WS_PROBE_INTERVAL_MS);
  }

  private async verifySseAuthOnClosedStream(): Promise<void> {
    try {
      const res = await fetch('/api/v1/auth/session', {
        method: 'GET',
        headers: { Accept: 'application/json' },
        credentials: 'same-origin',
      });
      if (res.status === 401 || res.status === 403) {
        this.authRevoked = true;
        this.close();
        return;
      }
      if (res.ok) {
        const data = (await res.json()) as RealtimeSessionState;
        if (data.authenticated !== true || data.mfa_pending === true) {
          this.authRevoked = true;
          this.close();
        }
      }
    } catch {
      // Transient network errors keep scheduled backoff recovery active
    }
  }

  private probeWebSocket(): void {
    if (!this.isSessionAllowed() || this.authRevoked || !this.isNavigatorOnline()) {
      return;
    }
    if (this.state !== 'sse-fallback' || this.probe) {
      return;
    }
    let socket: WebSocket;
    try {
      socket = new WebSocket(wsUrl(this.wsPath));
    } catch {
      return;
    }
    this.probe = socket;
    socket.onopen = () => {
      if (this.probe !== socket) {
        return;
      }
      this.probe = null;
      this.closeSse();
      this.attempt = 0;
      this.failures = 0;
      this.setDiagnostic(null);
      this.ws = socket;
      this.attachSocket(socket);
      this.setState('open');
      this.resetHeartbeatWatchdog();
      this.sendSubscribe([...this.subscriptions.keys()]);
    };
    socket.onclose = (event?: CloseEvent) => {
      if (this.probe === socket) {
        this.probe = null;
        if (event?.code === 4401) {
          this.authRevoked = true;
          this.close();
        } else if (event?.code === 4403 || event?.code === 1008) {
          const reason = this.formatWsPolicyDiagnostic(event.code, 'staying on SSE fallback.');
          this.setDiagnostic(reason);
          console.warn(`[RealtimeClient] ${reason}`);
        }
      }
    };
  }

  private closeProbe(): void {
    if (this.probe) {
      const socket = this.probe;
      this.probe = null;
      socket.close();
    }
  }

  private closeSse(): void {
    if (this.sse) {
      this.sse.close();
      this.sse = null;
    }
    if (this.probeTimer !== null) {
      clearInterval(this.probeTimer);
      this.probeTimer = null;
    }
  }

  private clearHeartbeatWatchdog(): void {
    if (this.heartbeatTimer !== null) {
      clearTimeout(this.heartbeatTimer);
      this.heartbeatTimer = null;
    }
  }

  private resetHeartbeatWatchdog(): void {
    this.clearHeartbeatWatchdog();
    if (this.state !== 'open' || !this.ws) {
      return;
    }
    this.heartbeatTimer = setTimeout(() => {
      this.heartbeatTimer = null;
      if (this.state !== 'open' || !this.ws) {
        return;
      }
      const staleSocket = this.ws;
      this.ws = null;
      staleSocket.close();
      console.warn(
        '[RealtimeClient] WebSocket heartbeat timeout after 60s of silence; triggering reconnect.',
      );
      this.onWsFailure('WebSocket heartbeat timeout (60s silence)');
    }, WS_HEARTBEAT_TIMEOUT_MS);
  }

  private clearTimers(): void {
    if (this.reconnectTimer !== null) {
      clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
    if (this.probeTimer !== null) {
      clearInterval(this.probeTimer);
      this.probeTimer = null;
    }
    this.clearHeartbeatWatchdog();
  }

  private remember(id: string): boolean {
    if (this.seen.has(id)) {
      return false;
    }
    this.seen.add(id);
    if (this.seen.size > DEDUP_CAPACITY) {
      const oldest = this.seen.values().next();
      if (!oldest.done) {
        this.seen.delete(oldest.value);
      }
    }
    return true;
  }

  private handleFrame(raw: string, sseName?: string): void {
    if (raw.length > MAX_EVENT_BYTES) {
      this.droppedEvents += 1;
      return;
    }
    let parsed: unknown;
    try {
      parsed = safeJsonParse(raw);
    } catch {
      this.droppedEvents += 1;
      return;
    }
    const obj = asRecord(parsed);
    if (!obj) {
      this.droppedEvents += 1;
      return;
    }
    const kind = typeof obj.type === 'string' ? obj.type : sseName;
    switch (kind) {
      case 'ping':
        this.sendFrame({ op: 'pong' });
        return;
      case 'subscribe_ack':
      case 'server.draining':
        return;
      case 'subscribe_error': {
        const channel = typeof obj.channel === 'string' ? obj.channel : '';
        const code = typeof obj.code === 'string' ? obj.code : 'UNKNOWN_ERROR';
        const reqId = typeof obj.req_id === 'string' ? obj.req_id : '';
        const safeCode = sanitizeLogField(code);
        const safeChannel = sanitizeLogField(channel);
        if (code !== 'NOT_FOUND') {
          console.warn(
            '[RealtimeClient] Subscription error (%s) for channel %s',
            safeCode,
            safeChannel || '(unknown)',
          );
        }
        this.setDiagnostic(
          `Realtime subscription failed (${safeCode}): ${safeChannel || 'unknown channel'}`,
        );
        this.emit(
          {
            id: `subscribe_error:${reqId || channel}:${code}`,
            channel,
            type: 'subscribe_error',
            payload: { code, channel, req_id: reqId },
          },
          false,
        );
        if (channel && (code === 'NOT_FOUND' || code === 'CHANNEL_LIMIT_EXCEEDED')) {
          this.subscriptions.delete(channel);
        }
        return;
      }
      case 'resync_required': {
        const latestEventId = typeof obj.latest_event_id === 'string' ? obj.latest_event_id : '';
        if (
          /^[1-9][0-9]*$/.test(latestEventId) &&
          latestEventId.length <= MAX_EVENT_ID_LENGTH &&
          (this.lastEventId === undefined ||
            !/^[1-9][0-9]*$/.test(this.lastEventId) ||
            BigInt(latestEventId) > BigInt(this.lastEventId))
        ) {
          this.lastEventId = latestEventId;
        }
        this.emit({ id: `resync:${latestEventId}`, channel: '*', type: kind, payload: {} }, false);
        return;
      }
      case 'channel.revoked': {
        const channel = typeof obj.channel === 'string' ? obj.channel : '';
        this.emit({ id: `revoked:${channel}`, channel, type: kind, payload: {} }, false);
        this.subscriptions.delete(channel);
        return;
      }
      default:
        this.handleDomainEvent(obj);
    }
  }

  private handleDomainEvent(obj: Record<string, unknown>): void {
    const rawId = obj.id ?? obj.event_id;
    const topic = obj.topic ?? obj.type;
    const payload = asRecord(obj.payload);
    if (
      typeof rawId !== 'string' ||
      rawId.length === 0 ||
      rawId.length > MAX_EVENT_ID_LENGTH ||
      typeof obj.channel !== 'string' ||
      typeof topic !== 'string' ||
      topic === 'event' ||
      payload === null
    ) {
      this.droppedEvents += 1;
      return;
    }
    if (topic.startsWith('notification.')) {
      const recipientId = payload.recipient_principal_id;
      const sessionPrincipalId =
        typeof this.session?.principal_id === 'string' && this.session.principal_id.length > 0
          ? this.session.principal_id
          : undefined;
      if (
        sessionPrincipalId !== undefined &&
        typeof recipientId === 'string' &&
        recipientId.length > 0 &&
        recipientId !== sessionPrincipalId
      ) {
        this.droppedEvents += 1;
        return;
      }
    }
    this.lastEventId = rawId;
    this.emit({ id: rawId, channel: obj.channel, type: topic, payload }, true);
  }

  private emit(event: RealtimeEvent, dedupe: boolean): void {
    if (dedupe && !this.remember(event.id)) {
      return;
    }
    for (const listener of this.eventListeners) {
      listener(event);
    }
    const handlers = this.subscriptions.get(event.channel);
    if (handlers) {
      for (const handler of handlers) {
        handler(event);
      }
    }
  }

  /** Testability hook: simulate a realtime event directly without network. */
  simulateEvent(event: RealtimeEvent): void {
    this.emit(event, true);
  }

  /** Testability hook: simulate receiving a raw WebSocket frame string. */
  simulateFrame(raw: string, sseName?: string): void {
    this.handleFrame(raw, sseName);
  }

  /** Testability hook: reset internal state, seen dedup set, and timers for tests. */
  resetForTesting(): void {
    this.close();
    this.seen.clear();
    this.droppedEvents = 0;
    this.attempt = 0;
    this.failures = 0;
    this.lastEventId = undefined;
    this.authRevoked = false;
    this.permanentlyClosed = false;
    this.setDiagnostic(null);
  }
}

let defaultClient: RealtimeClient | null = null;

export function getRealtimeClient(): RealtimeClient {
  defaultClient ??= new RealtimeClient();
  return defaultClient;
}

export function setRealtimeClient(client: RealtimeClient | null): void {
  defaultClient = client;
}

/** Subscribes to `channel` for the component lifetime. */
export function useRealtime(
  client: RealtimeClient,
  channel: string | null,
  handler: RealtimeEventHandler,
): void {
  useEffect(() => {
    if (channel === null) {
      return undefined;
    }
    return client.subscribe(channel, handler);
  }, [client, channel, handler]);
}

function stringField(payload: Record<string, unknown>, ...keys: string[]): string | undefined {
  for (const key of keys) {
    const value = payload[key];
    if (typeof value === 'string' && value.length > 0) {
      return value;
    }
  }
  return undefined;
}

export interface IssueUpdatedEventDetail {
  issue_key: string | undefined;
  project_key: string | undefined;
  topic: string;
  activity_event_type: string | undefined;
  to_state_id: string | undefined;
  to_state_name: string | undefined;
  actor_label: string | undefined;
  resync_required: boolean;
  type: string;
  payload: Record<string, unknown>;
}

function deriveProjectKey(payload: Record<string, unknown>, issueKey?: string): string | undefined {
  const explicit = stringField(payload, 'project_key', 'projectKey');
  if (explicit !== undefined) {
    return explicit;
  }
  if (issueKey?.includes('-')) {
    const prefix = issueKey.split('-', 1)[0];
    if (prefix && prefix.length > 0) {
      return prefix;
    }
  }
  return undefined;
}

function buildIssueUpdatedDetail(event: RealtimeEvent): IssueUpdatedEventDetail {
  const issueKey = stringField(event.payload, 'issue_key', 'issueKey', 'key');
  const projectKey = deriveProjectKey(event.payload, issueKey);
  return {
    issue_key: issueKey,
    project_key: projectKey,
    topic: event.type,
    activity_event_type: stringField(event.payload, 'activity_event_type', 'activityEventType'),
    to_state_id: stringField(event.payload, 'to_state_id', 'toStateId'),
    to_state_name: stringField(event.payload, 'to_state_name', 'to_state', 'toStateName', 'toState'),
    actor_label: stringField(event.payload, 'actor_label', 'actorLabel'),
    resync_required: event.type === 'resync_required',
    type: event.type,
    payload: event.payload,
  };
}

function dispatchIssueUpdated(event: RealtimeEvent): void {
  if (typeof window === 'undefined') {
    return;
  }
  window.dispatchEvent(
    new CustomEvent<IssueUpdatedEventDetail>('kb:issue-updated', {
      detail: buildIssueUpdatedDetail(event),
    }),
  );
}

function invalidateLinkObjectKeys(
  queryClient: QueryClient,
  payload: Record<string, unknown>,
  issueKey: string | undefined,
): void {
  const keys = new Set<string>();
  if (issueKey !== undefined) {
    keys.add(issueKey);
  }
  const sourceKey = stringField(payload, 'source_key', 'sourceKey');
  if (sourceKey !== undefined) {
    keys.add(sourceKey);
  }
  const targetKey = stringField(payload, 'target_key', 'targetKey');
  if (targetKey !== undefined) {
    keys.add(targetKey);
  }
  for (const key of keys) {
    void queryClient.invalidateQueries({ queryKey: qk.objectLinks(key) });
  }
}

/**
 * Maps incoming realtime events to active TanStack Query cache invalidations.
 * Handles issue, comment, link, sticky, gate, and resync events in < 1s.
 */
export function bindQueryInvalidation(client: RealtimeClient, queryClient: QueryClient): () => void {
  return client.onEvent((event) => {
    if (event.type === 'resync_required') {
      void queryClient.invalidateQueries();
      dispatchIssueUpdated(event);
      return;
    }

    // 1. Issue lifecycle & mutation events
    if (
      event.type === 'issue.created' ||
      event.type === 'issue.updated' ||
      event.type === 'issue.moved' ||
      event.type === 'issue.transitioned' ||
      event.type === 'issue.transition_rejected' ||
      event.type === 'issue.deleted'
    ) {
      const issueKey = stringField(event.payload, 'key', 'issue_key', 'issueKey');
      const projectKey = deriveProjectKey(event.payload, issueKey);
      const activityEventType = stringField(
        event.payload,
        'activity_event_type',
        'activityEventType',
      );

      if (issueKey !== undefined) {
        void queryClient.invalidateQueries({ queryKey: qk.issue(issueKey) });
        void queryClient.invalidateQueries({ queryKey: ['comments', issueKey] });
        void queryClient.invalidateQueries({
          predicate: (query) =>
            query.queryKey[0] === 'activity' && (query.queryKey[1] === issueKey || query.queryKey[1] === undefined),
        });
      }
      if (activityEventType === 'LINK_CREATED' || activityEventType === 'LINK_DELETED') {
        invalidateLinkObjectKeys(queryClient, event.payload, issueKey);
      }
      void queryClient.invalidateQueries({
        predicate: (query) =>
          query.queryKey[0] === 'issues' && (projectKey === undefined || query.queryKey[1] === projectKey),
      });
      void queryClient.invalidateQueries({ queryKey: ['your-work-issues'] });
      void queryClient.invalidateQueries({ queryKey: ['notifications'] });
      void queryClient.invalidateQueries({ queryKey: ['projects'] });
      dispatchIssueUpdated(event);
      return;
    }

    // 1b. Board column rebalance events
    if (event.type === 'column.rebalanced') {
      const projectKey = stringField(event.payload, 'project_key', 'projectKey');
      void queryClient.invalidateQueries({
        predicate: (query) =>
          query.queryKey[0] === 'issues' && (projectKey === undefined || query.queryKey[1] === projectKey),
      });
      void queryClient.invalidateQueries({ queryKey: ['your-work-issues'] });
      dispatchIssueUpdated(event);
      return;
    }

    // 2. Comment lifecycle events
    if (
      event.type === 'comment.created' ||
      event.type === 'comment.updated' ||
      event.type === 'comment.deleted'
    ) {
      const issueKey = stringField(event.payload, 'issue_key', 'issueKey', 'key');
      const commentId = stringField(event.payload, 'comment_id', 'commentId', 'id');
      if (issueKey === undefined && commentId === undefined) {
        return;
      }
      if (issueKey !== undefined) {
        void queryClient.invalidateQueries({ queryKey: qk.issue(issueKey) });
        void queryClient.invalidateQueries({ queryKey: ['comments', issueKey] });
        void queryClient.invalidateQueries({
          predicate: (query) =>
            query.queryKey[0] === 'activity' && (query.queryKey[1] === issueKey || query.queryKey[1] === undefined),
        });
      }
      if (commentId !== undefined) {
        void queryClient.invalidateQueries({ queryKey: ['comments', commentId] });
      }
      void queryClient.invalidateQueries({ queryKey: ['notifications'] });
      dispatchIssueUpdated(event);
      return;
    }

    // 2b. Object link lifecycle events
    if (event.type === 'link.created' || event.type === 'link.deleted') {
      const issueKey = stringField(event.payload, 'issue_key', 'issueKey', 'key');
      const sourceKey = stringField(event.payload, 'source_key', 'sourceKey');
      const targetKey = stringField(event.payload, 'target_key', 'targetKey');
      const projectKey = deriveProjectKey(event.payload, issueKey ?? sourceKey ?? targetKey);
      invalidateLinkObjectKeys(queryClient, event.payload, issueKey);
      for (const key of new Set(
        [issueKey, sourceKey, targetKey].filter((v): v is string => v !== undefined),
      )) {
        void queryClient.invalidateQueries({ queryKey: qk.issue(key) });
        void queryClient.invalidateQueries({
          predicate: (query) =>
            query.queryKey[0] === 'activity' && (query.queryKey[1] === key || query.queryKey[1] === undefined),
        });
      }
      void queryClient.invalidateQueries({
        predicate: (query) =>
          query.queryKey[0] === 'issues' && (projectKey === undefined || query.queryKey[1] === projectKey),
      });
      void queryClient.invalidateQueries({ queryKey: ['your-work-issues'] });
      dispatchIssueUpdated(event);
      return;
    }

    // 3. Project Stickies lifecycle events
    if (
      event.type === 'sticky.created' ||
      event.type === 'sticky.updated' ||
      event.type === 'sticky.promoted' ||
      event.type === 'sticky.deleted'
    ) {
      const projectKey = stringField(event.payload, 'project_key', 'projectKey');
      void queryClient.invalidateQueries({
        predicate: (query) =>
          query.queryKey[0] === 'stickies' &&
          (projectKey === undefined || query.queryKey[1] === projectKey || query.queryKey[1] === 'workspace'),
      });
      void queryClient.invalidateQueries({ queryKey: ['stickies'] });
      void queryClient.invalidateQueries({ queryKey: ['workspace-stickies'] });
      if (event.type === 'sticky.promoted') {
        void queryClient.invalidateQueries({
          predicate: (query) =>
            query.queryKey[0] === 'docs' && (projectKey === undefined || query.queryKey[2] === projectKey),
        });
      }
      return;
    }

    // 4. Gate status & workflow.gate.* events
    if (
      event.type === 'gate.updated' ||
      event.type.startsWith('workflow.gate.') ||
      event.type.startsWith('gate.')
    ) {
      const issueKey = stringField(event.payload, 'issue_key', 'issueKey', 'key');
      const projectKey = deriveProjectKey(event.payload, issueKey);
      if (issueKey !== undefined) {
        void queryClient.invalidateQueries({ queryKey: qk.issue(issueKey) });
      }
      void queryClient.invalidateQueries({
        predicate: (query) =>
          query.queryKey[0] === 'issues' && (projectKey === undefined || query.queryKey[1] === projectKey),
      });
      dispatchIssueUpdated(event);
      return;
    }

    // 5. Recipient-scoped notification events (KAN-310)
    if (event.type === 'notification.created') {
      void queryClient.invalidateQueries({ queryKey: ['notifications'] });
      return;
    }

    if (event.type === 'notification.read') {
      const notifId = stringField(event.payload, 'notification_id', 'notificationId', 'id');
      const cached = queryClient.getQueryData<{ items?: Record<string, unknown>[] }>(
        qk.notifications(),
      );
      if (notifId !== undefined && cached?.items?.some((item) => item.id === notifId)) {
        const nowIso = new Date().toISOString();
        queryClient.setQueryData<{ items: Record<string, unknown>[] }>(qk.notifications(), {
          ...cached,
          items: cached.items.map((item) =>
            item.id === notifId
              ? {
                  ...item,
                  read_at: item.read_at ?? nowIso,
                  read: true,
                }
              : item,
          ),
        });
      } else {
        void queryClient.invalidateQueries({ queryKey: ['notifications'] });
      }
      return;
    }

    if (event.type === 'notification.read_all') {
      const cached = queryClient.getQueryData<{ items?: Record<string, unknown>[] }>(
        qk.notifications(),
      );
      if (cached?.items) {
        const nowIso = new Date().toISOString();
        queryClient.setQueryData<{ items: Record<string, unknown>[] }>(qk.notifications(), {
          ...cached,
          items: cached.items.map((item) => ({
            ...item,
            read_at: item.read_at ?? nowIso,
            read: true,
          })),
        });
      } else {
        void queryClient.invalidateQueries({ queryKey: ['notifications'] });
      }
      return;
    }
  });
}
