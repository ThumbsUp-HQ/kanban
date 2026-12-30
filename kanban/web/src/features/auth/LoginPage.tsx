import React, { useCallback, useEffect, useState, useRef, type JSX } from 'react';
import { EmojiHint } from '../../components/emoji/EmojiHint';
import { BrandMark } from '../../components/ui/BrandMark';
import {
  fetchAuthCards,
  fetchSessionInfo,
  getWebauthnLoginOptions,
  verifyWebauthnLogin,
  resolveSafeNext,
  formatAuthError,
  type AuthCard,
  type AuthLoginResponse,
  type FormattedError,
  type MfaMethod,
} from './authApi';
import {
  clearPasskeyPreferred,
  isPasskeyPreferred,
  isWebAuthnCancelError,
  isWebAuthnSupported,
  prepareRequestOptions,
  serializeAssertionCredential,
  setPasskeyPreferred,
} from './webauthn';
import { apiFetch, setCsrfToken } from '../../api/client';
import { ApiProblem } from '../../api/problem';
import { AuthCardButton } from './AuthCardButton';
import { LdapLoginForm } from './LdapLoginForm';
import { LocalAdminDisclosure } from './LocalAdminDisclosure';
import { SecondFactorStep } from './SecondFactorStep';
import { emitAuthStateChanged, subscribeAuthStateChanged } from './authBroadcast';
import { copyToClipboard } from '../../utils/clipboard';
import { formatDocumentTitle, useDocumentTitle } from '../../app/documentTitle';
import './auth.css';

function isStrictSameOriginForwardTarget(target: string): boolean {
  if (!target.startsWith('/') || target.startsWith('//')) {
    return false;
  }
  const [pathOnly = ''] = target.split(/[?#]/);
  if (
    pathOnly === '/login' ||
    pathOnly.startsWith('/login/') ||
    pathOnly === '/setup' ||
    pathOnly.startsWith('/setup/')
  ) {
    return false;
  }
  try {
    const base =
      typeof window !== 'undefined' && window.location.origin
        ? window.location.origin
        : 'http://localhost';
    return new URL(target, base).origin === base;
  } catch {
    return false;
  }
}

export interface LoginPageProps {
  initialCards?: AuthCard[];
  initialNext?: string;
  onNavigate?: (url: string) => void;
}

export function LoginPage({
  initialCards,
  initialNext,
  onNavigate,
}: LoginPageProps): JSX.Element {
  useDocumentTitle(formatDocumentTitle(['Login']));
  const [cards, setCards] = useState<AuthCard[]>(initialCards ?? []);
  const [loading, setLoading] = useState(!initialCards);
  const [sessionChecked, setSessionChecked] = useState(false);
  const [expandedLdapSlug, setExpandedLdapSlug] = useState<string | null>(null);
  const [rememberMe, setRememberMe] = useState(true);
  const [passkeyLoading, setPasskeyLoading] = useState(false);
  const [passkeyPreferred, setPasskeyPreferredState] = useState<boolean>(() => isPasskeyPreferred());
  const [authEventSuppressedPasskey, setAuthEventSuppressedPasskey] = useState(false);
  const supportsWebAuthn = isWebAuthnSupported();
  const passkeyLoadingRef = useRef(false);
  const autoPasskeyAttemptedRef = useRef(false);

  // MFA second-factor state
  const [mfaChallenge, setMfaChallenge] = useState<{
    challengeId: string;
    methods: MfaMethod[];
    mfaDomainUnavailable?: boolean;
  } | null>(null);

  const [error, setError] = useState<FormattedError | null>(() => {
    const sp = new URLSearchParams(window.location.search);
    const hasError = sp.get('error') ?? sp.get('error_description');
    if (hasError && hasError.trim().length > 0) {
      return { message: 'Sign-in failed. Check your credentials and try again.' };
    }
    return null;
  });
  const [copiedCommand, setCopiedCommand] = useState(false);
  const [copiedLlms, setCopiedLlms] = useState(false);
  const copyTimeoutRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const llmsCopyTimeoutRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const autoForwardedRef = useRef(false);

  useEffect(() => {
    return () => {
      if (copyTimeoutRef.current) {
        clearTimeout(copyTimeoutRef.current);
      }
      if (llmsCopyTimeoutRef.current) {
        clearTimeout(llmsCopyTimeoutRef.current);
      }
    };
  }, []);

  const alertRef = useRef<HTMLDivElement | null>(null);

  // Resolve safe next parameter and passkey auto-prompt query flags
  const searchParams = new URLSearchParams(window.location.search);
  const rawNext = initialNext ?? searchParams.get('next') ?? '/';
  const safeNext = resolveSafeNext(rawNext);
  const hasUrlError = Boolean(
    (searchParams.get('error') ?? searchParams.get('error_description'))?.trim(),
  );
  const skipAutoPasskey =
    searchParams.get('logged_out') === '1' ||
    searchParams.get('no_auto_passkey') === '1' ||
    hasUrlError ||
    authEventSuppressedPasskey;

  useEffect(() => {
    if (typeof window === 'undefined') {
      return undefined;
    }
    const handleAuthTeardown = (): void => {
      setCsrfToken(null);
      setAuthEventSuppressedPasskey(true);
      autoPasskeyAttemptedRef.current = true;
    };
    window.addEventListener('kb:auth-logout', handleAuthTeardown);
    window.addEventListener('kb:auth-unauthorized', handleAuthTeardown);
    return () => {
      window.removeEventListener('kb:auth-logout', handleAuthTeardown);
      window.removeEventListener('kb:auth-unauthorized', handleAuthTeardown);
    };
  }, []);

  const navigateTo = useCallback(
    (target: string) => {
      if (onNavigate) {
        onNavigate(target);
      } else {
        window.location.assign(target);
      }
    },
    [onNavigate],
  );

  const handleAuthSuccess = useCallback(() => {
    navigateTo(safeNext);
  }, [navigateTo, safeNext]);

  const routeToSetupEnrollment = useCallback(() => {
    if (autoForwardedRef.current) return;
    autoForwardedRef.current = true;
    navigateTo(`/setup?next=${encodeURIComponent(safeNext)}`);
  }, [navigateTo, safeNext]);

  const syncSessionState = useCallback(
    async (isMountedRef?: { current: boolean }): Promise<void> => {
      try {
        const sessionInfo = await fetchSessionInfo();
        if (isMountedRef && !isMountedRef.current) return;
        if (sessionInfo.authenticated && sessionInfo.mfa_pending) {
          if (sessionInfo.mfa_enrollment_required === true) {
            routeToSetupEnrollment();
            return;
          }
          setMfaChallenge({
            challengeId: sessionInfo.session_id ?? 'session-mfa',
            methods:
              sessionInfo.mfa_methods && sessionInfo.mfa_methods.length > 0
                ? sessionInfo.mfa_methods
                : ['webauthn', 'totp', 'recovery'],
            mfaDomainUnavailable: sessionInfo.mfa_domain_unavailable === true,
          });
          return;
        }
        if (
          sessionInfo.authenticated &&
          !sessionInfo.mfa_pending &&
          !autoForwardedRef.current &&
          isStrictSameOriginForwardTarget(safeNext)
        ) {
          autoForwardedRef.current = true;
          handleAuthSuccess();
        }
      } catch {
        // Session bootstrap error non-fatal; continue to card fetching
      }
    },
    [handleAuthSuccess, routeToSetupEnrollment, safeNext],
  );

  useEffect(() => {
    const isMounted = { current: true };
    void (async () => {
      try {
        await syncSessionState(isMounted);
      } finally {
        if (isMounted.current) {
          setSessionChecked(true);
        }
      }

      if (initialCards) return;

      try {
        const response = await fetchAuthCards();
        if (isMounted.current) {
          setCards(response.cards);
        }
      } catch (err) {
        if (isMounted.current) {
          setError(formatAuthError(err));
        }
      } finally {
        if (isMounted.current) {
          setLoading(false);
        }
      }
    })();

    const unsubscribeBroadcast = subscribeAuthStateChanged(() => {
      void syncSessionState(isMounted);
    });

    const handleVisibilityChange = (): void => {
      if (typeof document !== 'undefined' && document.visibilityState === 'visible') {
        void syncSessionState(isMounted);
      }
    };

    if (typeof document !== 'undefined') {
      document.addEventListener('visibilitychange', handleVisibilityChange);
    }

    return () => {
      isMounted.current = false;
      unsubscribeBroadcast();
      if (typeof document !== 'undefined') {
        document.removeEventListener('visibilitychange', handleVisibilityChange);
      }
    };
  }, [initialCards, syncSessionState]);

  useEffect(() => {
    if (error && alertRef.current) {
      alertRef.current.focus();
    }
  }, [error]);

  const handlePasskeyLogin = useCallback(async () => {
    if (passkeyLoadingRef.current) return;
    passkeyLoadingRef.current = true;
    setPasskeyLoading(true);
    setError(null);

    try {
      const options = await getWebauthnLoginOptions();
      const requestOptions = prepareRequestOptions(options);
      const credential = (await navigator.credentials.get({
        publicKey: requestOptions,
      })) as PublicKeyCredential | null;

      if (!credential) {
        throw new Error('WEBAUTHN_FAILED');
      }

      const serialized = serializeAssertionCredential(credential);
      await verifyWebauthnLogin({
        credential: serialized,
        remember_me: rememberMe,
      });

      setPasskeyPreferred();
      setPasskeyPreferredState(true);
      emitAuthStateChanged();
      handleAuthSuccess();
    } catch (err: unknown) {
      if (isWebAuthnCancelError(err)) {
        return;
      }
      if (err instanceof ApiProblem) {
        if (err.code === 'MFA_INVALID' || err.code === 'WEBAUTHN_FAILED') {
          setError({
            message: 'Passkey verification failed. Try again or use another sign-in method.',
            code: err.code,
          });
        } else {
          setError(formatAuthError(err));
        }
      } else {
        setError({
          message: 'Passkey verification failed. Try again or use another sign-in method.',
          code: 'WEBAUTHN_FAILED',
        });
      }
    } finally {
      passkeyLoadingRef.current = false;
      setPasskeyLoading(false);
    }
  }, [handleAuthSuccess, rememberMe]);

  const handleUseAnotherMethod = () => {
    clearPasskeyPreferred();
    setPasskeyPreferredState(false);
    setError(null);
  };

  useEffect(() => {
    if (
      !sessionChecked ||
      loading ||
      mfaChallenge !== null ||
      cards.length === 0 ||
      !supportsWebAuthn ||
      !passkeyPreferred ||
      skipAutoPasskey ||
      autoPasskeyAttemptedRef.current
    ) {
      return;
    }
    autoPasskeyAttemptedRef.current = true;
    void handlePasskeyLogin();
  }, [
    sessionChecked,
    loading,
    mfaChallenge,
    cards.length,
    supportsWebAuthn,
    passkeyPreferred,
    skipAutoPasskey,
    handlePasskeyLogin,
  ]);

  const handleLoginResponse = (response: AuthLoginResponse) => {
    setError(null);
    if (response.mfa_enrollment_required === true) {
      routeToSetupEnrollment();
      return;
    }
    if (response.status === 'mfa_required') {
      setMfaChallenge({
        challengeId: response.challenge_id,
        methods: response.methods,
        mfaDomainUnavailable: response.mfa_domain_unavailable === true,
      });
    } else {
      emitAuthStateChanged();
      handleAuthSuccess();
    }
  };

  const handleCopyLlmsUrl = async () => {
    const origin =
      typeof window !== 'undefined' &&
      window.location.origin &&
      window.location.origin !== 'null'
        ? window.location.origin
        : 'http://localhost:8080';
    const ok = await copyToClipboard(`${origin}/llms.txt`);
    if (ok) {
      setCopiedLlms(true);
      if (llmsCopyTimeoutRef.current) {
        clearTimeout(llmsCopyTimeoutRef.current);
      }
      llmsCopyTimeoutRef.current = setTimeout(() => {
        setCopiedLlms(false);
      }, 2000);
    }
  };

  const handleCopyUnlockCommand = async () => {
    const cmd = 'kanban-ctl auth emergency-unlock --enable-local-admin';
    try {
      await navigator.clipboard.writeText(cmd);
      setCopiedCommand(true);
      if (copyTimeoutRef.current) {
        clearTimeout(copyTimeoutRef.current);
      }
      copyTimeoutRef.current = setTimeout(() => {
        setCopiedCommand(false);
      }, 2000);
    } catch {
      // fallback
    }
  };

  // Filter top-level cards (OIDC, OAUTH2, LDAP) preserving server sort order
  const safeCards = cards;
  const topCards = safeCards.filter((c) => c.provider_kind !== 'LOCAL_ADMIN');
  const hasLocalAdmin = safeCards.some((c) => c.provider_kind === 'LOCAL_ADMIN');

  return (
    <>
      <a href="#main" className="kb-skip-link">
        Skip to content
      </a>
      <main
        id="main"
        tabIndex={-1}
        className="auth-container"
        data-testid="login-page"
        aria-labelledby="login-title"
      >
        <div className="auth-panel">
        <header className="auth-header">
          <div className="auth-header-title-row">
            <h1 id="login-title" className="auth-title">
              <BrandMark size="lg" testId="login-brand-mark" />{' '}
              <span className="auth-title-text">
                Workspace <span className="auth-title-nowrap">Sign-in</span>
              </span>
            </h1>
            <EmojiHint
              kind="access"
              label="About sign-in security"
              content="Sign-in cards are listed in the order set by your Server Admin. Accounts link by card and subject ID only, never by matching email."
            />
          </div>
          <p className="auth-subtitle">
            Sign in to access your workspace tickets, docs, and projects.
          </p>
        </header>

        {error ? (
          <div
            ref={alertRef}
            className="auth-alert"
            role="alert"
            tabIndex={-1}
            aria-live="assertive"
          >
            <div className="auth-alert-content">
              <span>{error.message}</span>
              {error.code === 'RATE_LIMITED' ? (
                <EmojiHint
                  kind="warning"
                  label="About sign-in rate limits"
                  content="Sign-in attempts are limited per account and per network address to block password guessing."
                />
              ) : null}
            </div>
            <button
              type="button"
              className="auth-copy-btn"
              onClick={() => { setError(null); }}
              aria-label="Dismiss error"
            >
              ×
            </button>
          </div>
        ) : null}

        {mfaChallenge ? (
          <SecondFactorStep
            challengeId={mfaChallenge.challengeId}
            methods={mfaChallenge.methods}
            mfaDomainUnavailable={mfaChallenge.mfaDomainUnavailable}
            onSuccess={() => {
              emitAuthStateChanged();
              handleAuthSuccess();
            }}
            onError={(err) => { setError(err); }}
            onSessionExpired={() => {
              setMfaChallenge(null);
              setError({
                message: 'Your sign-in session expired. Start again.',
                code: 'CHALLENGE_EXPIRED',
              });
              void apiFetch('POST', '/api/v1/auth/logout' as never).catch(() => undefined);
            }}
            onCancel={() => {
              setMfaChallenge(null);
              setError(null);
              void apiFetch('POST', '/api/v1/auth/logout' as never).catch(() => undefined);
            }}
          />
        ) : loading ? (
          <div className="auth-empty-state">Loading authentication providers...</div>
        ) : cards.length === 0 ? (
          <div className="auth-empty-state">
            <p>No sign-in methods are enabled.</p>
            <p>A Server Admin can restore access with:</p>
            <div className="auth-empty-command-box">
              <code className="auth-code">
                kanban-ctl auth emergency-unlock --enable-local-admin
              </code>
              <button
                type="button"
                className="auth-copy-btn"
                onClick={() => {
                  void handleCopyUnlockCommand();
                }}
              >
                {copiedCommand ? 'Copied!' : 'Copy'}
              </button>
            </div>
          </div>
        ) : (
          <>
            {/* Remember Me Persistent Session Option (KANBA-186) */}
            <div className="auth-remember-me-container">
              <label className="auth-checkbox-label" htmlFor="login-remember-me">
                <input
                  id="login-remember-me"
                  data-testid="login-remember-me-checkbox"
                  type="checkbox"
                  className="auth-checkbox-input"
                  checked={rememberMe}
                  onChange={(e) => { setRememberMe(e.target.checked); }}
                />
                <span className="auth-checkbox-text">Keep me signed in on this device</span>
              </label>
              <EmojiHint
                kind="access"
                label="About persistent sessions"
                content="Keeps your session active across browser restarts for up to 30 days (7 days idle). Uncheck on public or shared computers."
              />
            </div>

            {supportsWebAuthn ? (
              <div className="auth-section auth-passkey-section">
                <button
                  type="button"
                  className="auth-card-button auth-passkey-button"
                  data-testid="passkey-signin-btn"
                  disabled={passkeyLoading}
                  aria-busy={passkeyLoading}
                  onClick={() => {
                    void handlePasskeyLogin();
                  }}
                >
                  <span className="auth-card-main-content">
                    <span className="auth-card-icon" aria-hidden="true">
                      🔑
                    </span>
                    <span className="auth-card-text-wrap">
                      <span className="auth-card-display-name">
                        {passkeyLoading ? 'Awaiting Passkey...' : 'Sign in with Passkey'}
                      </span>
                      <span className="auth-card-subtext">
                        Instant sign-in with your device Passkey or security key
                      </span>
                    </span>
                  </span>
                </button>
                {passkeyPreferred ? (
                  <div className="auth-fallback-action">
                    <button
                      type="button"
                      className="auth-fallback-btn"
                      data-testid="passkey-use-another-btn"
                      disabled={passkeyLoading}
                      onClick={handleUseAnotherMethod}
                    >
                      Use another sign-in method
                    </button>
                  </div>
                ) : null}
                {topCards.length > 0 || hasLocalAdmin ? (
                  <div className="auth-divider auth-passkey-divider">
                    <span>or sign in with</span>
                  </div>
                ) : null}
              </div>
            ) : null}

            {topCards.length > 0 ? (
              <div className="auth-section">
                <ul className="auth-card-list" role="list">
                  {topCards.map((card, index) => {
                    const isPrimary = index === 0;
                    const isExpanded = expandedLdapSlug === card.slug;
                    const formId = `ldap-form-${card.slug}`;

                    return (
                      <li key={card.id} className="auth-card-item">
                        <AuthCardButton
                          card={card}
                          isPrimary={isPrimary}
                          next={safeNext}
                          rememberMe={rememberMe}
                          isLdapExpanded={isExpanded}
                          onToggleLdap={() => { setExpandedLdapSlug((prev) => (prev === card.slug ? null : card.slug)); }
                          }
                          formId={formId}
                        />
                        {card.provider_kind === 'LDAP' && isExpanded ? (
                          <LdapLoginForm
                            card={card}
                            formId={formId}
                            rememberMe={rememberMe}
                            onSuccess={handleLoginResponse}
                            onError={(err) => { setError(err); }}
                            onCollapse={() => { setExpandedLdapSlug(null); }}
                          />
                        ) : null}
                      </li>
                    );
                  })}
                </ul>
              </div>
            ) : null}

            {hasLocalAdmin ? (
              <div className="auth-section">
                {topCards.length > 0 ? (
                  <div className="auth-divider">
                    <span>or Local Administrator</span>
                  </div>
                ) : null}
                <LocalAdminDisclosure
                  rememberMe={rememberMe}
                  onSuccess={handleLoginResponse}
                  onError={(err) => { setError(err); }}
                />
              </div>
            ) : null}

            <footer className="auth-agent-footer" data-testid="login-agent-footer">
              <span className="auth-agent-footer-text">
                Connecting an agent? Point it at <code>/llms.txt</code>
              </span>
              <button
                type="button"
                className="auth-agent-footer-copy-btn"
                data-testid="login-copy-llms-btn"
                onClick={() => {
                  void handleCopyLlmsUrl();
                }}
              >
                <span className="auth-agent-copy-label">
                  {copiedLlms ? 'Copied URL' : 'Copy /llms.txt'}
                </span>
              </button>
              <span role="status" aria-live="polite" className="sr-only">
                {copiedLlms ? 'Copied /llms.txt URL to clipboard.' : ''}
              </span>
            </footer>
          </>
        )}
      </div>
    </main>
    </>
  );
}
