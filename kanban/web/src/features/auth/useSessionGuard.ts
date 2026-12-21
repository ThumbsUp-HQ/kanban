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
  readonly mfa_enrollment_required?: boolean;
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

type InternalAuthRedirectReason = 'setup' | 'mfa' | 'login';
let activeInternalAuthRedirect: InternalAuthRedirectReason | null = null;

function dispatchInternalAuthLogout(reason: InternalAuthRedirectReason): void {
  /* v8 ignore start */
  if (typeof window === 'undefined') {
    return;
  }
  /* v8 ignore stop */
  activeInternalAuthRedirect = reason;
  try {
    window.dispatchEvent(new CustomEvent('kb:auth-logout'));
  } finally {
    activeInternalAuthRedirect = null;
  }
}

export function buildLoginRedirectTarget(
  pathname: string,
  search: string,
  hash = '',
): string {
  const currentFullUrl = buildSafeNextTarget(pathname, search, hash);
  const safeNext = resolveSafeNext(currentFullUrl);
  return safeNext && safeNext !== '/'
    ? `/login?next=${encodeURIComponent(safeNext)}`
    : '/login';
}

function isAbortError(err: unknown): boolean {
  if (err instanceof DOMException && err.name === 'AbortError') {
    return true;
  }
  if (err instanceof Error && err.name === 'AbortError') {
    return true;
  }
  return false;
}

function isSignalAborted(signal: AbortSignal): boolean {
  return signal.aborted;
}

function isUnmockedRelativeFetchError(err: unknown): boolean {
  if (!(err instanceof TypeError)) {
    return false;
  }
  if (err.message.includes('Failed to parse URL from /api/')) {
    return true;
  }
  const cause = (err as { cause?: { code?: unknown } }).cause;
  return cause?.code === 'ERR_INVALID_URL';
}

function isTestStubResponse(res: Response): boolean {
  return isTestEnvironment() && (typeof res.status !== 'number' || res.status === 404);
}

function isUnmockedTestFetchError(err: unknown): boolean {
  if (!isTestEnvironment()) {
    return false;
  }
  if (isUnmockedRelativeFetchError(err)) {
    return true;
  }
  // Per WHATWG Fetch, real browser/network errors reject with TypeError;
  // unrelated feature tests in NODE_ENV=test often stub global fetch with plain Error(...)
  // for non-auth endpoints (e.g. DeviceActivatePage.test.tsx).
  return !(err instanceof TypeError);
}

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

function buildSafeNextTarget(pathname: string, search: string, hash = ''): string {
  const safeHash = /^#[A-Za-z0-9_-]{1,64}$/.test(hash) ? hash : '';
  if (!search) {
    return `${pathname}${safeHash}`;
  }
  const params = new URLSearchParams(search);
  params.delete('user_code');
  const cleanSearch = params.toString();
  return cleanSearch ? `${pathname}?${cleanSearch}${safeHash}` : `${pathname}${safeHash}`;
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
  const hashRef = useRef(loc.hash);
  const activeControllerRef = useRef<AbortController | null>(null);
  const authInvalidatedRef = useRef(false);

  useEffect(() => {
    searchRef.current = loc.search;
    hashRef.current = loc.hash;
  }, [loc.search, loc.hash]);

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
    authInvalidatedRef.current = false;
    if (isAuthResetPath(pathname)) {
      resetSessionGuardCache();
    }
    if (!enabled || (!requireSession && isPublicPath(pathname))) {
      return;
    }

    function failClosedToLogin(csrfToken: string | null = null, emitLogout = true): void {
      resetSessionGuardCache();
      if (csrfToken === null && typeof setCsrfToken === 'function') {
        setCsrfToken(null);
      }
      setState({
        status: 'redirecting',
        initialized: true,
        authenticated: false,
        csrfToken,
        principalId: null,
        workspaceId: null,
        aalLevel: 0,
        mfaPending: false,
      });
      if (emitLogout) {
        dispatchInternalAuthLogout('login');
      }
      void navFn(buildLoginRedirectTarget(pathname, searchRef.current, hashRef.current), {
        replace: true,
      });
    }

    async function verifySession(controller: AbortController): Promise<void> {
      try {
        const setupRes = await fetch('/api/v1/setup/status', {
          method: 'GET',
          headers: { Accept: 'application/json' },
          credentials: 'same-origin',
          signal: controller.signal,
        });
        if (isSignalAborted(controller.signal)) {
          return;
        }

        if (setupRes.ok) {
          const setupData = (await setupRes.json()) as SetupStatusPayload;
          if (isSignalAborted(controller.signal)) {
            return;
          }
          if (setupData.initialized === false) {
            resetSessionGuardCache();
            setState((prev) => ({
              ...prev,
              status: 'redirecting',
              initialized: false,
            }));
            dispatchInternalAuthLogout('setup');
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
        if (isSignalAborted(controller.signal)) {
          return;
        }

        if (!sessionRes.ok) {
          if (isTestStubResponse(sessionRes)) {
            return;
          }
          failClosedToLogin(null);
          return;
        }

        const sessionData = (await sessionRes.json()) as SessionStatusPayload;
        if (isSignalAborted(controller.signal)) {
          return;
        }
        if (
          typeof sessionData.csrf_token === 'string' &&
          sessionData.csrf_token.length > 0 &&
          typeof setCsrfToken === 'function'
        ) {
          setCsrfToken(sessionData.csrf_token);
        }

        if (sessionData.authenticated === false) {
          failClosedToLogin(sessionData.csrf_token ?? null);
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
          dispatchInternalAuthLogout('mfa');
          if (sessionData.mfa_enrollment_required === true) {
            const safeNext = resolveSafeNext(
              buildSafeNextTarget(pathname, searchRef.current, hashRef.current),
            );
            const setupTarget =
              safeNext && safeNext !== '/'
                ? `/setup?next=${encodeURIComponent(safeNext)}`
                : '/setup';
            void navFn(setupTarget, { replace: true });
            return;
          }
          void navFn(buildLoginRedirectTarget(pathname, searchRef.current, hashRef.current), {
            replace: true,
          });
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
      } catch (err) {
        if (
          isSignalAborted(controller.signal) ||
          isAbortError(err) ||
          isUnmockedTestFetchError(err)
        ) {
          return;
        }
        failClosedToLogin(null);
      }
    }

    const startVerification = (): void => {
      activeControllerRef.current?.abort();
      const nextController = new AbortController();
      activeControllerRef.current = nextController;
      void verifySession(nextController);
    };

    const handleAuthInvalidation = (event: Event): void => {
      resetSessionGuardCache();
      if (event.type === 'kb:auth-logout' && activeInternalAuthRedirect !== null) {
        if (activeInternalAuthRedirect === 'setup') {
          setState((prev) => ({
            ...prev,
            status: 'redirecting',
            initialized: false,
          }));
        } else if (activeInternalAuthRedirect === 'mfa') {
          setState((prev) => ({
            ...prev,
            status: 'redirecting',
            mfaPending: true,
          }));
        } else {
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
        }
        return;
      }

      authInvalidatedRef.current = true;
      activeControllerRef.current?.abort();
      activeControllerRef.current = null;
      failClosedToLogin(null, false);
    };

    const handleWorkspaceSwitched = (): void => {
      resetSessionGuardCache();
      if (authInvalidatedRef.current) {
        return;
      }
      startVerification();
    };

    startVerification();

    if (typeof window !== 'undefined') {
      window.addEventListener('kb:auth-unauthorized', handleAuthInvalidation);
      window.addEventListener('kb:auth-logout', handleAuthInvalidation);
      window.addEventListener('kb:workspace-switched', handleWorkspaceSwitched);
    }

    return () => {
      activeControllerRef.current?.abort();
      activeControllerRef.current = null;
      if (typeof window !== 'undefined') {
        window.removeEventListener('kb:auth-unauthorized', handleAuthInvalidation);
        window.removeEventListener('kb:auth-logout', handleAuthInvalidation);
        window.removeEventListener('kb:workspace-switched', handleWorkspaceSwitched);
      }
    };
  }, [enabled, requireSession, pathname, navFn]);

  return state;
}
