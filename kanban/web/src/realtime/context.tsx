import React, {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type JSX,
  type ReactNode,
} from 'react';
import { useInRouterContext, useLocation } from 'react-router';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  RealtimeClient,
  bindQueryInvalidation,
  getRealtimeClient,
  type RealtimeEvent,
  type RealtimeEventHandler,
  type RealtimeSessionState,
} from '../api/realtime';
import { type RealtimeState } from '../api/RealtimeStatus';
import { isStoryEnabled } from '../config/storyMode';

export interface RealtimeContextValue {
  client: RealtimeClient;
  state: RealtimeState;
  reconnectScheduled?: boolean | undefined;
  diagnostic?: string | null | undefined;
}

export const RealtimeContext = createContext<RealtimeContextValue | null>(null);

const providerMountCounts = new WeakMap<RealtimeClient, number>();

function getProviderMountCount(client: RealtimeClient): number {
  return providerMountCounts.get(client) ?? 0;
}

function acquireProviderMount(client: RealtimeClient): number {
  const next = getProviderMountCount(client) + 1;
  providerMountCounts.set(client, next);
  return next;
}

function releaseProviderMount(client: RealtimeClient): number {
  const next = Math.max(0, getProviderMountCount(client) - 1);
  if (next === 0) {
    providerMountCounts.delete(client);
  } else {
    providerMountCounts.set(client, next);
  }
  return next;
}

export function isAuthStorageKey(key: string | null): boolean {
  if (key === null) {
    return true;
  }
  const lower = key.toLowerCase();
  return (
    lower.startsWith('kb_auth') ||
    lower.startsWith('kb.auth') ||
    lower.startsWith('kb:auth') ||
    lower === 'kb_logout' ||
    lower.startsWith('kb_logout') ||
    lower.startsWith('kb.logout') ||
    lower.startsWith('kb:logout') ||
    lower === 'kb_session' ||
    lower.startsWith('kb_session') ||
    lower.startsWith('kb.session') ||
    lower.startsWith('kb:session')
  );
}

function didControlledStorageChangeAuth(
  event: StorageEvent,
  currentSession: RealtimeSessionState | null,
): boolean {
  if (event.key === null || (event.oldValue !== null && event.oldValue === event.newValue)) {
    return false;
  }
  const lowerKey = event.key.toLowerCase();
  if (lowerKey.includes('logout')) {
    return event.newValue !== '0' && event.newValue !== 'false';
  }
  if (event.newValue !== null) {
    try {
      const parsed = JSON.parse(event.newValue) as unknown;
      if (parsed !== null && typeof parsed === 'object' && !Array.isArray(parsed)) {
        const rec = parsed as Record<string, unknown>;
        if (rec.authenticated === false || rec.mfa_pending === true) {
          return true;
        }
        return (
          (rec.principal_id !== undefined && rec.principal_id !== currentSession?.principal_id) ||
          (rec.workspace_id !== undefined && rec.workspace_id !== currentSession?.workspace_id)
        );
      }
    } catch {
      // Non-JSON string value
    }
    return !(lowerKey.includes('principal') && event.newValue === currentSession?.principal_id);
  }
  return event.oldValue !== null;
}

export interface RealtimeProviderProps {
  client?: RealtimeClient | undefined;
  autoConnect?: boolean | undefined;
  bindInvalidation?: boolean | undefined;
  session?: RealtimeSessionState | null | undefined;
  children: ReactNode;
}

const PUBLIC_AUTH_ROUTE_PREFIXES: readonly string[] = [
  '/login',
  '/setup',
  '/activate',
  '/oauth/device',
  '/share',
  '/docs',
  '/help',
  '/__dev',
];

export function isPublicAuthRoute(pathname?: string): boolean {
  const rawPath =
    pathname ??
    /* v8 ignore next */
    (typeof window !== 'undefined' ? window.location.pathname : '');
  if (!rawPath) {
    return false;
  }
  const queryIdx = rawPath.indexOf('?');
  const noQuery = queryIdx >= 0 ? rawPath.slice(0, queryIdx) : rawPath;
  const hashIdx = noQuery.indexOf('#');
  const cleanPath = hashIdx >= 0 ? noQuery.slice(0, hashIdx) : noQuery;
  return PUBLIC_AUTH_ROUTE_PREFIXES.some(
    (prefix) => cleanPath === prefix || cleanPath.startsWith(`${prefix}/`),
  );
}

interface RealtimeProviderInnerProps extends RealtimeProviderProps {
  pathname: string;
}

function RealtimeProviderInner({
  client: propClient,
  autoConnect = true,
  bindInvalidation = true,
  session: propSession,
  pathname,
  children,
}: RealtimeProviderInnerProps): JSX.Element {
  const parentCtx = useContext(RealtimeContext);
  const queryClient = useQueryClient();
  const [client] = useState<RealtimeClient>(() => propClient ?? getRealtimeClient());
  const isNestedSameClient =
    parentCtx !== null && parentCtx.client === client && propSession === undefined;

  const [state, setState] = useState<RealtimeState>(() => client.state);
  const [reconnectScheduled, setReconnectScheduled] = useState<boolean>(() =>
    typeof client.isReconnectScheduled === 'function' ? client.isReconnectScheduled() : false,
  );
  const [diagnostic, setDiagnostic] = useState<string | null>(() => client.lastDiagnostic ?? null);
  const isPublicRoute = isPublicAuthRoute(pathname);
  const devBridgeEnabled = isStoryEnabled(
    import.meta.env.DEV,
    import.meta.env.VITE_ENABLE_STORY,
  );
  const lastValidSessionRef = useRef<RealtimeSessionState | null>(null);

  const sessionQuery = useQuery<RealtimeSessionState | null>({
    queryKey: ['auth', 'session'],
    queryFn: async ({ signal }) => {
      try {
        const res = await fetch('/api/v1/auth/session', {
          method: 'GET',
          headers: { Accept: 'application/json' },
          credentials: 'same-origin',
          signal,
        });
        if (res.ok) {
          const data = (await res.json()) as RealtimeSessionState;
          if (data.authenticated === true && data.mfa_pending !== true) {
            lastValidSessionRef.current = data;
          } else {
            lastValidSessionRef.current = null;
          }
          return data;
        }
        if (res.status === 401 || res.status === 403) {
          lastValidSessionRef.current = null;
          return { authenticated: false, mfa_pending: false };
        }
      } catch {
        // Transient network failure: preserve last valid session if available
      }
      return lastValidSessionRef.current;
    },
    staleTime: 5000,
    retry: false,
    enabled:
      !isNestedSameClient && propSession === undefined && autoConnect && !isPublicRoute,
  });

  const effectiveSession: RealtimeSessionState = useMemo(() => {
    if (isPublicRoute) {
      return { authenticated: false, mfa_pending: false };
    }
    if (propSession !== undefined) {
      return propSession ?? { authenticated: false, mfa_pending: false };
    }
    const data = sessionQuery.data;
    if (data?.authenticated === true && data.mfa_pending !== true) {
      return data;
    }
    return { authenticated: false, mfa_pending: false };
  }, [isPublicRoute, propSession, sessionQuery.data]);

  const isPermitted =
    !isPublicRoute &&
    effectiveSession.authenticated === true &&
    effectiveSession.mfa_pending !== true;

  // Acquire mount refcount during layout phase before any outgoing sibling's useEffect cleanup runs.
  useLayoutEffect(() => {
    acquireProviderMount(client);
  }, [client]);

  useEffect(() => {
    return () => {
      const remaining = releaseProviderMount(client);
      if (remaining === 0) {
        client.setSession(null, { autoConnect: false });
        if (client.state !== 'closed') {
          client.close();
        }
      }
    };
  }, [client]);

  useEffect(() => {
    if (isNestedSameClient) {
      return undefined;
    }
    const unsubState = client.onStateChange((nextState) => {
      setState(nextState);
      setReconnectScheduled(
        typeof client.isReconnectScheduled === 'function' ? client.isReconnectScheduled() : false,
      );
    });
    const unsubDiag =
      typeof client.onDiagnosticChange === 'function'
        ? client.onDiagnosticChange((nextDiag) => {
            setDiagnostic(nextDiag);
          })
        : () => {
            /* optional on partial test stubs */
          };
    return () => {
      unsubState();
      unsubDiag();
    };
  }, [client, isNestedSameClient]);

  useEffect(() => {
    if (isNestedSameClient || !bindInvalidation) {
      return undefined;
    }
    return bindQueryInvalidation(client, queryClient);
  }, [client, queryClient, bindInvalidation, isNestedSameClient]);

  useEffect(() => {
    /* v8 ignore next 3 */
    if (isNestedSameClient || typeof window === 'undefined') {
      return undefined;
    }
    const win = window as unknown as { __kanbanRealtimeClient?: RealtimeClient };
    if (!devBridgeEnabled || isPublicRoute) {
      if (win.__kanbanRealtimeClient === client) {
        delete win.__kanbanRealtimeClient;
      }
      return undefined;
    }
    win.__kanbanRealtimeClient = client;
    return () => {
      if (getProviderMountCount(client) === 0 && win.__kanbanRealtimeClient === client) {
        delete win.__kanbanRealtimeClient;
      }
    };
  }, [client, devBridgeEnabled, isPublicRoute, isNestedSameClient]);

  useEffect(() => {
    if (isNestedSameClient) {
      return;
    }
    client.setSession(effectiveSession, { autoConnect: false });
    if (autoConnect && isPermitted) {
      if (client.state === 'closed') {
        client.connect();
      }
    } else if (!isPermitted && client.state !== 'closed') {
      client.close();
    }
  }, [client, effectiveSession, autoConnect, isPermitted, isNestedSameClient]);

  const refetchSession = sessionQuery.refetch;

  const verifySessionAfterStorage = useCallback(async (): Promise<void> => {
    try {
      const res = await fetch('/api/v1/auth/session', {
        method: 'GET',
        headers: { Accept: 'application/json' },
        credentials: 'same-origin',
      });
      if (res.status === 401 || res.status === 403) {
        lastValidSessionRef.current = null;
        client.setSession({ authenticated: false, mfa_pending: false }, { autoConnect: false });
        void queryClient.invalidateQueries({ queryKey: ['auth', 'session'] });
        return;
      }
      if (!res.ok) {
        return;
      }
      const next = (await res.json()) as RealtimeSessionState;
      if (next.authenticated !== true || next.mfa_pending === true) {
        lastValidSessionRef.current = null;
        client.setSession(next, { autoConnect: false });
        void queryClient.invalidateQueries({ queryKey: ['auth', 'session'] });
        return;
      }
      const prev = lastValidSessionRef.current ?? client.getSession();
      lastValidSessionRef.current = next;
      if (prev?.principal_id !== next.principal_id) {
        client.setSession(next, { autoConnect: false });
        if (autoConnect) {
          client.reconnect();
        }
        void queryClient.invalidateQueries({ queryKey: ['auth', 'session'] });
      } else if (prev?.workspace_id !== next.workspace_id) {
        client.setSession(next, { autoConnect });
        void queryClient.invalidateQueries({ queryKey: ['auth', 'session'] });
      }
    } catch {
      // Transient error: do not close active realtime session
    }
  }, [client, queryClient, autoConnect]);

  useEffect(() => {
    /* v8 ignore next 3 */
    if (isNestedSameClient || typeof window === 'undefined') {
      return undefined;
    }
    const handleExplicitLogout = () => {
      lastValidSessionRef.current = null;
      void queryClient.invalidateQueries({ queryKey: ['auth', 'session'] });
      if (client.state !== 'closed') {
        client.close();
      }
    };
    const handleStorage = (event: StorageEvent) => {
      if (!isAuthStorageKey(event.key)) {
        return;
      }
      if (!isPermitted) {
        void queryClient.invalidateQueries({ queryKey: ['auth', 'session'] });
        if (client.state !== 'closed') {
          client.close();
        }
        return;
      }
      if (propSession !== undefined) {
        if (didControlledStorageChangeAuth(event, client.getSession())) {
          void queryClient.invalidateQueries({ queryKey: ['auth', 'session'] });
          if (client.state !== 'closed') {
            client.close();
          }
        }
        return;
      }
      void verifySessionAfterStorage();
    };
    const handleRecoveryTrigger = () => {
      if (isPublicRoute || !autoConnect) {
        return;
      }
      if (typeof navigator !== 'undefined' && !navigator.onLine) {
        return;
      }
      if (propSession === undefined) {
        void refetchSession();
      }
      if (
        isPermitted &&
        !client.isAuthRevoked() &&
        (client.state === 'closed' || client.state === 'reconnecting')
      ) {
        client.recover();
      }
    };
    const handleVisibilityRecovery = () => {
      if (typeof document !== 'undefined' && document.visibilityState === 'visible') {
        handleRecoveryTrigger();
      }
    };
    window.addEventListener('kb:auth-logout', handleExplicitLogout);
    window.addEventListener('storage', handleStorage);
    window.addEventListener('online', handleRecoveryTrigger);
    if (typeof document !== 'undefined') {
      document.addEventListener('visibilitychange', handleVisibilityRecovery);
    }
    return () => {
      window.removeEventListener('kb:auth-logout', handleExplicitLogout);
      window.removeEventListener('storage', handleStorage);
      window.removeEventListener('online', handleRecoveryTrigger);
      if (typeof document !== 'undefined') {
        document.removeEventListener('visibilitychange', handleVisibilityRecovery);
      }
    };
  }, [
    client,
    queryClient,
    isNestedSameClient,
    isPermitted,
    isPublicRoute,
    autoConnect,
    propSession,
    refetchSession,
    verifySessionAfterStorage,
  ]);

  const value = useMemo<RealtimeContextValue>(
    () =>
      isNestedSameClient
        ? parentCtx
        : { client, state, reconnectScheduled, diagnostic },
    [isNestedSameClient, parentCtx, client, state, reconnectScheduled, diagnostic],
  );

  return <RealtimeContext.Provider value={value}>{children}</RealtimeContext.Provider>;
}

function RealtimeProviderRouted(props: RealtimeProviderProps): JSX.Element {
  const location = useLocation();
  return <RealtimeProviderInner {...props} pathname={location.pathname} />;
}

function RealtimeProviderStatic(props: RealtimeProviderProps): JSX.Element {
  const [, setRevision] = useState(0);

  useEffect(() => {
    /* v8 ignore next 3 */
    if (typeof window === 'undefined') {
      return undefined;
    }
    const syncPath = () => {
      setRevision((prev) => prev + 1);
    };
    window.addEventListener('popstate', syncPath);
    return () => {
      window.removeEventListener('popstate', syncPath);
    };
  }, []);

  /* v8 ignore next */
  const currentWindowPath = typeof window !== 'undefined' ? window.location.pathname : '';

  return <RealtimeProviderInner {...props} pathname={currentWindowPath} />;
}

/**
 * Universal Realtime provider mounting client WebSocket / SSE connection
 * and binding TanStack Query cache invalidations across the authenticated shell tree.
 * Strictly gated so NO /ws or /sse connection is opened unless
 * session?.authenticated === true && session?.mfa_pending !== true (KAN-7)
 * and never active on public/anonymous routes (KAN-765).
 */
export function RealtimeProvider(props: RealtimeProviderProps): JSX.Element {
  const inRouter = useInRouterContext();
  if (inRouter) {
    return <RealtimeProviderRouted {...props} />;
  }
  return <RealtimeProviderStatic {...props} />;
}

/**
 * Hook to access the active RealtimeClient instance.
 */
export function useRealtimeClient(): RealtimeClient {
  const ctx = useContext(RealtimeContext);
  return ctx ? ctx.client : getRealtimeClient();
}

/**
 * Hook to read the active live connection state ('connecting' | 'open' | 'reconnecting' | 'sse-fallback' | 'closed').
 */
export function useRealtimeLiveState(): RealtimeState {
  const ctx = useContext(RealtimeContext);
  return ctx ? ctx.state : 'open';
}

/**
 * Hook to subscribe to a realtime channel (e.g. `workspace:<id>`, `project:<id>`, `issue:<id>`).
 * Keeps the channel subscribed for the component lifetime and routes events to handler.
 */
export function useRealtimeSubscription(
  channel: string | (string | null | undefined)[] | null | undefined,
  handler?: RealtimeEventHandler,
): void {
  const client = useRealtimeClient();
  const savedHandler = useRef<RealtimeEventHandler | undefined>(handler);

  useEffect(() => {
    savedHandler.current = handler;
  });

  const channels = useMemo(() => {
    if (!channel) return [];
    if (Array.isArray(channel)) {
      return channel.filter((c): c is string => typeof c === 'string' && c.length > 0);
    }
    return [channel];
  }, [channel]);

  useEffect(() => {
    if (channels.length === 0) {
      return undefined;
    }
    const stableHandler: RealtimeEventHandler = (event: RealtimeEvent) => {
      savedHandler.current?.(event);
    };
    const unsubs = channels.map((ch) => client.subscribe(ch, stableHandler));
    return () => {
      for (const unsub of unsubs) {
        unsub();
      }
    };
  }, [client, channels]);
}
