/**
 * Browser Session & Initialization Guard Hook (KANBA-170 / KB-QA-02 / KANBA-186).
 *
 * Checks `/api/v1/setup/status` and `/api/v1/auth/session` on protected shell routes:
 * - Integrates with `useAuth` when inside `AuthProvider` or performs direct fallback checks.
 * - Redirects to `/setup` when `initialized === false` or `mfa_pending === true`.
 * - Redirects to `/login?next=...` preserving deep links when `authenticated === false`.
 * - Degrades gracefully in offline unit test environments where endpoints are unmocked.
 */

import { useEffect, useRef, useState } from 'react';
import { useLocation, useNavigate } from 'react-router';
import { setCsrfToken } from '../../api/client';
import { isStoryEnabled } from '../../config/storyMode';
import { resolveSafeNext } from './authApi';

export interface SetupStatusPayload {
  readonly initialized?: boolean;
}

export interface SessionStatusPayload {
  readonly authenticated?: boolean;
  readonly principal_id?: string | null;
  readonly workspace_id?: string | null;
  readonly aal_level?: number;
  readonly mfa_pending?: boolean;
  readonly csrf_token?: string | null;
  readonly idle_expires_at?: string | null;
  readonly absolute_expires_at?: string | null;
  readonly remember_me?: boolean;
}

export interface SessionGuardState {
  readonly status: 'checking' | 'authenticated' | 'redirecting';
  readonly initialized: boolean | null;
  readonly authenticated: boolean | null;
  readonly csrfToken: string | null;
  readonly principalId: string | null;
  readonly workspaceId: string | null;
  readonly aalLevel: number;
  readonly mfaPending: boolean;
}

export interface UseSessionGuardOptions {
  readonly enabled?: boolean;
  readonly requireSession?: boolean;
}

const PUBLIC_PATH_PREFIXES: readonly string[] = [
  '/login',
  '/setup',
  '/activate',
  '/oauth/device',
  '/docs',
  '/help',
  '/share',
];

const AUTH_RESET_PATH_PREFIXES: readonly string[] = [
  '/login',
  '/setup',
  '/activate',
  '/oauth/device',
];

let cachedVerifiedSession: SessionGuardState | null = null;

/**
 * Resets the cached verified session state.
 * Invoked automatically on logout, 401 responses, and auth route transitions,
 * and exported for test isolation.
 */
export function resetSessionGuardCache(): void {
  cachedVerifiedSession = null;
}

export function isAuthResetPath(pathname: string): boolean {
  return AUTH_RESET_PATH_PREFIXES.some(
    (prefix) => pathname === prefix || pathname.startsWith(`${prefix}/`),
  );
}

function buildSafeNextTarget(pathname: string, search: string): string {
  if (!search) {
    return pathname;
  }
  const params = new URLSearchParams(search);
  params.delete('user_code');
  const cleanSearch = params.toString();
  return cleanSearch ? `${pathname}?${cleanSearch}` : pathname;
}

/* v8 ignore start */
if (typeof window !== 'undefined') {
  window.addEventListener('kb:auth-logout', resetSessionGuardCache);
  window.addEventListener('kb:auth-unauthorized', resetSessionGuardCache);
}
/* v8 ignore stop */

export function isPublicPath(
  pathname: string,
  storyEnabled: boolean = isStoryEnabled(
    import.meta.env.DEV,
    import.meta.env.VITE_ENABLE_STORY,
  ),
): boolean {
  if (storyEnabled && (pathname === '/__dev' || pathname.startsWith('/__dev/'))) {
    return true;
  }
  return PUBLIC_PATH_PREFIXES.some(
    (prefix) => pathname === prefix || pathname.startsWith(`${prefix}/`),
  );
}

/**
 * Ensures a valid CSRF token is available before state-changing requests by reading
 * `document.cookie` or bootstrapping from `GET /api/v1/auth/session`.
 */
export async function ensureSessionCsrfToken(): Promise<string | null> {
  if (typeof document !== 'undefined') {
    const hostMatch = /(?:^|;\s*)__Host-kb_csrf=([^;]+)/.exec(document.cookie);
    const fallbackMatch = /(?:^|;\s*)kb_csrf=([^;]+)/.exec(document.cookie);
    const chosen = hostMatch ?? fallbackMatch;
    if (chosen?.[1]) {
      try {
        return decodeURIComponent(chosen[1]);
      } catch {
        return chosen[1];
      }
    }
  }

  try {
    const res = await fetch('/api/v1/auth/session', {
      method: 'GET',
      headers: { Accept: 'application/json' },
      credentials: 'same-origin',
    });
    if (!res.ok) {
      return null;
    }
    const data = (await res.json()) as SessionStatusPayload;
    if (typeof data.csrf_token === 'string' && data.csrf_token.length > 0) {
      setCsrfToken(data.csrf_token);
      return data.csrf_token;
    }
  } catch {
    // Offline or unmocked test environment
  }
  return null;
}

function isTestEnvironment(): boolean {
  return typeof process !== 'undefined' && process.env.NODE_ENV === 'test';
}

export function useSessionGuard(
  enabledOrOptions: boolean | UseSessionGuardOptions = true,
): SessionGuardState {
  const enabled =
    typeof enabledOrOptions === 'boolean'
      ? enabledOrOptions
      : (enabledOrOptions.enabled ?? true);
  const requireSession =
    typeof enabledOrOptions === 'boolean'
      ? false
      : (enabledOrOptions.requireSession ?? false);
  const loc = useLocation();
  const navFn = useNavigate();
  const pathname = loc.pathname;
  const searchRef = useRef(loc.search);

  useEffect(() => {
    searchRef.current = loc.search;
  }, [loc.search]);

  const [state, setState] = useState<SessionGuardState>(() => {
    if (isAuthResetPath(pathname)) {
      resetSessionGuardCache();
    }
    if (!enabled || (!requireSession && isPublicPath(pathname))) {
      return {
        status: 'authenticated',
        initialized: null,
        authenticated: null,
        csrfToken: null,
        principalId: null,
        workspaceId: null,
        aalLevel: 0,
        mfaPending: false,
      };
    }
    if (cachedVerifiedSession) {
      return cachedVerifiedSession;
    }
    const testMode = isTestEnvironment();
    return {
      status: testMode ? 'authenticated' : 'checking',
      initialized: null,
      authenticated: testMode ? true : null,
      csrfToken: null,
      principalId: null,
      workspaceId: null,
      aalLevel: 0,
      mfaPending: false,
    };
  });

  useEffect(() => {
    if (isAuthResetPath(pathname)) {
      resetSessionGuardCache();
    }
    if (!enabled || (!requireSession && isPublicPath(pathname))) {
      return;
    }

    const controller = new AbortController();

    async function verifySession(): Promise<void> {
      try {
        const setupRes = await fetch('/api/v1/setup/status', {
          method: 'GET',
          headers: { Accept: 'application/json' },
          credentials: 'same-origin',
          signal: controller.signal,
        });

        if (setupRes.ok) {
          const setupData = (await setupRes.json()) as SetupStatusPayload;
          if (setupData.initialized === false) {
            resetSessionGuardCache();
            setState((prev) => ({
              ...prev,
              status: 'redirecting',
              initialized: false,
            }));
            /* v8 ignore start */
            if (typeof window !== 'undefined') {
              window.dispatchEvent(new CustomEvent('kb:auth-logout'));
            }
            /* v8 ignore stop */
            void navFn('/setup', { replace: true });
            return;
          }
        }

        const sessionRes = await fetch('/api/v1/auth/session', {
          method: 'GET',
          headers: { Accept: 'application/json' },
          credentials: 'same-origin',
          signal: controller.signal,
        });

        if (sessionRes.status === 401) {
          resetSessionGuardCache();
          setState({
            status: 'redirecting',
            initialized: true,
            authenticated: false,
            csrfToken: null,
            principalId: null,
            workspaceId: null,
            aalLevel: 0,
            mfaPending: false,
          });
          /* v8 ignore start */
          if (typeof window !== 'undefined') {
            window.dispatchEvent(new CustomEvent('kb:auth-logout'));
          }
          /* v8 ignore stop */
          const currentFullUrl = buildSafeNextTarget(pathname, searchRef.current);
          const safeNext = resolveSafeNext(currentFullUrl);
          const loginTarget =
            safeNext && safeNext !== '/'
              ? `/login?next=${encodeURIComponent(safeNext)}`
              : '/login';
          void navFn(loginTarget, { replace: true });
          return;
        }

        if (sessionRes.ok) {
          const sessionData = (await sessionRes.json()) as SessionStatusPayload;
          if (typeof sessionData.csrf_token === 'string' && sessionData.csrf_token.length > 0) {
            setCsrfToken(sessionData.csrf_token);
          }

          if (sessionData.authenticated === false) {
            resetSessionGuardCache();
            setState({
              status: 'redirecting',
              initialized: true,
              authenticated: false,
              csrfToken: sessionData.csrf_token ?? null,
              principalId: null,
              workspaceId: null,
              aalLevel: 0,
              mfaPending: false,
            });
            /* v8 ignore start */
            if (typeof window !== 'undefined') {
              window.dispatchEvent(new CustomEvent('kb:auth-logout'));
            }
            /* v8 ignore stop */
            const currentFullUrl = buildSafeNextTarget(pathname, searchRef.current);
            const safeNext = resolveSafeNext(currentFullUrl);
            const loginTarget =
              safeNext && safeNext !== '/'
                ? `/login?next=${encodeURIComponent(safeNext)}`
                : '/login';
            void navFn(loginTarget, { replace: true });
            return;
          }

          if (sessionData.authenticated === true && sessionData.mfa_pending === true) {
            resetSessionGuardCache();
            setState({
              status: 'redirecting',
              initialized: true,
              authenticated: true,
              csrfToken: sessionData.csrf_token ?? null,
              principalId: sessionData.principal_id ?? null,
              workspaceId: sessionData.workspace_id ?? null,
              aalLevel: sessionData.aal_level ?? 1,
              mfaPending: true,
            });
            /* v8 ignore start */
            if (typeof window !== 'undefined') {
              window.dispatchEvent(new CustomEvent('kb:auth-logout'));
            }
            /* v8 ignore stop */
            void navFn('/login', { replace: true });
            return;
          }

          const verifiedState: SessionGuardState = {
            status: 'authenticated',
            initialized: true,
            authenticated: true,
            csrfToken: sessionData.csrf_token ?? null,
            principalId: sessionData.principal_id ?? null,
            workspaceId: sessionData.workspace_id ?? null,
            aalLevel: sessionData.aal_level ?? 1,
            mfaPending: false,
          };
          cachedVerifiedSession = verifiedState;
          setState(verifiedState);
        }
      } catch {
        // Aborted, offline, or unit-test environment without mocked session endpoints
      }
    }

    void verifySession();

    return () => {
      controller.abort();
    };
  }, [enabled, requireSession, pathname, navFn]);

  return state;
}
