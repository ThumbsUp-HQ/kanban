import React, {
  createContext,
  useContext,
  useEffect,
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
}

export const RealtimeContext = createContext<RealtimeContextValue | null>(null);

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
  const queryClient = useQueryClient();
  const [client] = useState<RealtimeClient>(() => propClient ?? getRealtimeClient());
  const [state, setState] = useState<RealtimeState>(() => client.state);
  const isPublicRoute = isPublicAuthRoute(pathname);
  const devBridgeEnabled = isStoryEnabled(
    import.meta.env.DEV,
    import.meta.env.VITE_ENABLE_STORY,
  );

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
          return (await res.json()) as RealtimeSessionState;
        }
      } catch {
        // Fallback
      }
      return { authenticated: false, mfa_pending: false };
    },
    staleTime: 5000,
    retry: false,
    enabled: propSession === undefined && autoConnect && !isPublicRoute,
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

  useEffect(() => {
    return client.onStateChange((nextState) => {
      setState(nextState);
    });
  }, [client]);

  useEffect(() => {
    if (!bindInvalidation) {
      return undefined;
    }
    return bindQueryInvalidation(client, queryClient);
  }, [client, queryClient, bindInvalidation]);

  useEffect(() => {
    /* v8 ignore next 3 */
    if (typeof window === 'undefined') {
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
      if (win.__kanbanRealtimeClient === client) {
        delete win.__kanbanRealtimeClient;
      }
    };
  }, [client, devBridgeEnabled, isPublicRoute]);

  useEffect(() => {
    client.setSession(effectiveSession, { autoConnect: false });
    if (autoConnect && isPermitted) {
      if (client.state === 'closed') {
        client.connect();
      }
    } else if (!isPermitted && client.state !== 'closed') {
      client.close();
    }
  }, [client, effectiveSession, autoConnect, isPermitted]);

  useEffect(() => {
    return () => {
      client.setSession(null, { autoConnect: false });
      if (client.state !== 'closed') {
        client.close();
      }
    };
  }, [client]);

  useEffect(() => {
    /* v8 ignore next 3 */
    if (typeof window === 'undefined') {
      return undefined;
    }
    const handleAuthChange = () => {
      void queryClient.invalidateQueries({ queryKey: ['auth', 'session'] });
      if (client.state !== 'closed') {
        client.close();
      }
    };
    window.addEventListener('kb:auth-logout', handleAuthChange);
    window.addEventListener('storage', handleAuthChange);
    return () => {
      window.removeEventListener('kb:auth-logout', handleAuthChange);
      window.removeEventListener('storage', handleAuthChange);
    };
  }, [client, queryClient]);

  const value = useMemo<RealtimeContextValue>(() => ({ client, state }), [client, state]);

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
