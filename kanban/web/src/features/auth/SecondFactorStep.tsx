import React, { useCallback, useEffect, useRef, useState, type JSX } from 'react';
import type { MfaMethod, FormattedError } from './authApi';
import {
  getWebauthnAssertionOptions,
  verifyWebauthnAssertion,
  verifyTotp,
  verifyRecoveryCode,
  formatAuthError,
} from './authApi';
import {
  base64urlToBuffer,
  serializeAssertionCredential,
  isWebAuthnSupported,
  setPasskeyPreferred,
  isWebAuthnCancelError,
} from './webauthn';
import './auth.css';

export interface SecondFactorStepProps {
  challengeId: string;
  methods: MfaMethod[];
  mfaDomainUnavailable?: boolean | undefined;
  onSuccess: () => void;
  onError: (formattedError: FormattedError) => void;
  onSessionExpired: () => void;
  onCancel?: () => void;
  cancelButtonLabel?: string;
}

export function SecondFactorStep({
  challengeId,
  methods,
  mfaDomainUnavailable,
  onSuccess,
  onError,
  onSessionExpired,
  onCancel,
  cancelButtonLabel,
}: SecondFactorStepProps): JSX.Element {
  const supportsWebAuthn = isWebAuthnSupported();

  // Normalize activeMethods so 'webauthn' comes before 'totp' and 'recovery'
  const rawMethods: MfaMethod[] = methods.length > 0 ? methods : ['webauthn', 'totp', 'recovery'];
  const activeMethods: MfaMethod[] = [];
  if (rawMethods.includes('webauthn')) {
    activeMethods.push('webauthn');
  }
  if (rawMethods.includes('totp')) {
    activeMethods.push('totp');
  }
  if (rawMethods.includes('recovery')) {
    activeMethods.push('recovery');
  }
  for (const m of rawMethods) {
    if (!activeMethods.includes(m)) {
      activeMethods.push(m);
    }
  }

  const defaultMethod: MfaMethod =
    activeMethods.includes('webauthn') && supportsWebAuthn
      ? 'webauthn'
      : activeMethods.includes('totp')
        ? 'totp'
        : activeMethods[0] ?? 'totp';
  const [selectedMethod, setSelectedMethod] = useState<MfaMethod>(defaultMethod);

  const [totpCode, setTotpCode] = useState('');
  const [recoveryCode, setRecoveryCode] = useState('');
  const [isVerifying, setIsVerifying] = useState(false);
  const verifyingRef = useRef(false);
  const abortControllerRef = useRef<AbortController | null>(null);
  const isMountedRef = useRef(true);
  const passkeyBtnRef = useRef<HTMLButtonElement | null>(null);
  const autoFocusedRef = useRef(false);

  const abortPendingAssertion = useCallback(() => {
    const controller = abortControllerRef.current;
    abortControllerRef.current = null;
    if (controller) {
      controller.abort();
    }
    verifyingRef.current = false;
    if (isMountedRef.current) {
      setIsVerifying(false);
    }
  }, []);

  useEffect(() => {
    isMountedRef.current = true;
    return () => {
      isMountedRef.current = false;
      const controller = abortControllerRef.current;
      abortControllerRef.current = null;
      if (controller) {
        controller.abort();
      }
      verifyingRef.current = false;
    };
  }, []);

  useEffect(() => {
    if (
      autoFocusedRef.current ||
      mfaDomainUnavailable ||
      selectedMethod !== 'webauthn' ||
      !supportsWebAuthn
    ) {
      return;
    }
    autoFocusedRef.current = true;
    passkeyBtnRef.current?.focus();
  }, [mfaDomainUnavailable, selectedMethod, supportsWebAuthn]);

  const handleAssertion = useCallback(async () => {
    if (verifyingRef.current) return;
    verifyingRef.current = true;
    const controller = new AbortController();
    const isAborted = (): boolean => controller.signal.aborted;
    abortControllerRef.current = controller;
    setIsVerifying(true);

    try {
      const { options } = await getWebauthnAssertionOptions({ challenge_id: challengeId });
      if (isAborted()) {
        return;
      }

      const requestOptions: PublicKeyCredentialRequestOptions = {
        challenge: base64urlToBuffer(options.challenge),
        timeout: options.timeout ?? 60000,
        userVerification: options.userVerification ?? 'required',
        ...(options.rpId ? { rpId: options.rpId } : {}),
        ...(options.allowCredentials
          ? {
              allowCredentials: options.allowCredentials.map((cred) => ({
                id: base64urlToBuffer(cred.id),
                type: cred.type as PublicKeyCredentialType,
                transports: cred.transports as AuthenticatorTransport[],
              })),
            }
          : {}),
      };

      const credential = (await navigator.credentials.get({
        publicKey: requestOptions,
        signal: controller.signal,
      })) as PublicKeyCredential | null;

      if (isAborted()) {
        return;
      }

      if (!credential) {
        throw new Error('WEBAUTHN_FAILED');
      }

      const serialized = serializeAssertionCredential(credential);
      await verifyWebauthnAssertion({
        challenge_id: challengeId,
        credential: serialized,
      });

      if (isAborted()) {
        return;
      }

      setPasskeyPreferred();
      onSuccess();
    } catch (err: unknown) {
      if (isAborted() || isWebAuthnCancelError(err)) {
        return;
      }
      const formatted = formatAuthError(err);
      if (formatted.code === 'CHALLENGE_EXPIRED') {
        onSessionExpired();
      } else {
        onError({
          message: 'Passkey verification failed. Try again or use an authenticator code.',
          code: 'WEBAUTHN_FAILED',
        });
      }
    } finally {
      if (abortControllerRef.current === controller) {
        abortControllerRef.current = null;
      }
      if (!isAborted()) {
        verifyingRef.current = false;
        if (isMountedRef.current) {
          setIsVerifying(false);
        }
      }
    }
  }, [challengeId, onError, onSessionExpired, onSuccess]);

  if (mfaDomainUnavailable) {
    return (
      <div className="auth-section" data-testid="mfa-domain-unavailable-alert" role="alert">
        <div className="auth-alert">
          <div className="auth-alert-content">
            Your account requires 2FA, but your enrolled passkey is bound to a different domain and no
            authenticator app (TOTP) or recovery code is configured for this domain. Sign in from your
            registered passkey domain or ask an administrator for assistance.
          </div>
        </div>
        {onCancel ? (
          <div className="auth-cancel-row">
            <button
              type="button"
              className="auth-copy-btn"
              onClick={onCancel}
            >
              {cancelButtonLabel ?? 'Back to Sign In'}
            </button>
          </div>
        ) : null}
      </div>
    );
  }

  const submitTotp = async (codeStr: string) => {
    if (isVerifying) return;
    setIsVerifying(true);

    try {
      await verifyTotp({
        challenge_id: challengeId,
        code: codeStr,
      });
      onSuccess();
    } catch (err) {
      const formatted = formatAuthError(err);
      if (formatted.code === 'CHALLENGE_EXPIRED') {
        onSessionExpired();
      } else {
        onError(formatted);
      }
    } finally {
      setIsVerifying(false);
    }
  };

  const handleTotpChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    // Strip non-digits and normalize spaces (e.g. pasted '12 34 56' -> '123456')
    const cleaned = e.target.value.replace(/\D/g, '').slice(0, 6);
    setTotpCode(cleaned);

    // Auto-fire submit when exactly 6 digits are entered
    if (cleaned.length === 6) {
      void submitTotp(cleaned);
    }
  };

  const handleRecoverySubmit = async (e: React.SyntheticEvent) => {
    e.preventDefault();
    if (isVerifying) return;

    const trimmed = recoveryCode.trim();
    if (!/^[A-Za-z0-9-]{8,32}$/.test(trimmed)) {
      onError({ message: 'Invalid recovery code format.', code: 'INVALID_CREDENTIALS' });
      return;
    }

    setIsVerifying(true);
    try {
      await verifyRecoveryCode({
        challenge_id: challengeId,
        code: trimmed,
      });
      onSuccess();
    } catch (err) {
      const formatted = formatAuthError(err);
      if (formatted.code === 'CHALLENGE_EXPIRED') {
        onSessionExpired();
      } else {
        onError(formatted);
      }
    } finally {
      setIsVerifying(false);
    }
  };

  const enabledMethods = activeMethods.filter(
    (method) => !(method === 'webauthn' && !supportsWebAuthn),
  );

  return (
    <div className="auth-second-factor-step" data-testid="second-factor-step">
      <div className="auth-tablist" role="tablist" aria-label="Second factor methods">
        {activeMethods.map((m, index) => {
          const isSelected = selectedMethod === m;
          const isPasskeyDisabled = m === 'webauthn' && !supportsWebAuthn;
          let label = 'Passkey';
          if (m === 'totp') label = 'Authenticator code';
          if (m === 'recovery') label = 'Recovery code';

          const handleKeyDown = (e: React.KeyboardEvent<HTMLButtonElement>) => {
            if (enabledMethods.length === 0) return;
            const currentEnabledIdx = enabledMethods.indexOf(m);
            let nextEnabledIdx: number | null = null;
            if (e.key === 'ArrowRight' || e.key === 'ArrowDown') {
              e.preventDefault();
              nextEnabledIdx =
                currentEnabledIdx >= 0 ? (currentEnabledIdx + 1) % enabledMethods.length : 0;
            } else if (e.key === 'ArrowLeft' || e.key === 'ArrowUp') {
              e.preventDefault();
              nextEnabledIdx =
                currentEnabledIdx >= 0
                  ? (currentEnabledIdx - 1 + enabledMethods.length) % enabledMethods.length
                  : enabledMethods.length - 1;
            } else if (e.key === 'Home') {
              e.preventDefault();
              nextEnabledIdx = 0;
            } else if (e.key === 'End') {
              e.preventDefault();
              nextEnabledIdx = enabledMethods.length - 1;
            }
            if (nextEnabledIdx !== null) {
              const target = enabledMethods[nextEnabledIdx];
              if (target) {
                if (target !== 'webauthn') {
                  abortPendingAssertion();
                }
                setSelectedMethod(target);
                const targetDomIdx = activeMethods.indexOf(target);
                const buttons =
                  e.currentTarget.parentElement?.querySelectorAll<HTMLButtonElement>('[role="tab"]');
                if (targetDomIdx >= 0) {
                  buttons?.[targetDomIdx]?.focus();
                }
              }
            }
          };

          const methodKey = typeof m === 'string' && m.length > 0 ? m : `mfa-${String(index)}`;
          return (
            <button
              key={methodKey}
              id={`mfa-tab-${methodKey}`}
              role="tab"
              type="button"
              className="auth-tab"
              aria-selected={isSelected}
              aria-controls="mfa-active-tabpanel"
              aria-disabled={isPasskeyDisabled ? 'true' : undefined}
              disabled={isPasskeyDisabled}
              tabIndex={isSelected ? 0 : -1}
              onKeyDown={handleKeyDown}
              onClick={() => {
                if (!isPasskeyDisabled) {
                  if (m !== 'webauthn') {
                    abortPendingAssertion();
                  }
                  setSelectedMethod(m);
                }
              }}
            >
              {label}
            </button>
          );
        })}
      </div>

      {selectedMethod === 'webauthn' && (
        <div
          id="mfa-active-tabpanel"
          className="auth-tab-panel"
          role="tabpanel"
          aria-labelledby="mfa-tab-webauthn"
        >
          {!supportsWebAuthn ? (
            <p className="auth-empty-state">
              This browser does not support passkeys. Use an authenticator code.
            </p>
          ) : (
            <div className="auth-form">
              <p className="auth-label">
                Click below to verify your identity using your device Passkey or security key.
              </p>
              <button
                ref={passkeyBtnRef}
                type="button"
                className="auth-submit-btn"
                data-testid="webauthn-verify-btn"
                onClick={() => {
                  void handleAssertion();
                }}
                disabled={isVerifying}
                aria-busy={isVerifying}
              >
                {isVerifying ? (
                  <>
                    <span className="auth-spinner" aria-hidden="true" />
                    <span>Awaiting Passkey...</span>
                  </>
                ) : (
                  'Use passkey'
                )}
              </button>
              {activeMethods.includes('totp') && (
                <div className="auth-fallback-action">
                  <button
                    type="button"
                    className="auth-fallback-btn"
                    data-testid="use-totp-fallback-btn"
                    onClick={() => {
                      abortPendingAssertion();
                      setSelectedMethod('totp');
                    }}
                  >
                    Use 6-digit authenticator code instead
                  </button>
                </div>
              )}
            </div>
          )}
        </div>
      )}

      {selectedMethod === 'totp' && (
        <div
          id="mfa-active-tabpanel"
          className="auth-tab-panel"
          role="tabpanel"
          aria-labelledby="mfa-tab-totp"
        >
          <form
            className="auth-form"
            onSubmit={(e) => {
              e.preventDefault();
              if (totpCode.length === 6) {
                void submitTotp(totpCode);
              }
            }}
          >
            <div className="auth-field">
              <label className="auth-label" htmlFor="totp-code-input">
                6-digit Authenticator Code
              </label>
              <input
                id="totp-code-input"
                className="auth-input auth-mono"
                type="text"
                inputMode="numeric"
                autoComplete="one-time-code"
                pattern="^[0-9]{6}$"
                maxLength={6}
                value={totpCode}
                onChange={handleTotpChange}
                placeholder="123456"
                required
                disabled={isVerifying}
                autoFocus
              />
            </div>
            <button
              type="submit"
              className="auth-submit-btn"
              disabled={isVerifying || totpCode.length !== 6}
              aria-busy={isVerifying}
            >
              {isVerifying ? 'Verifying code...' : 'Verify code'}
            </button>
          </form>
        </div>
      )}

      {selectedMethod === 'recovery' && (
        <div
          id="mfa-active-tabpanel"
          className="auth-tab-panel"
          role="tabpanel"
          aria-labelledby="mfa-tab-recovery"
        >
          <form
            className="auth-form"
            onSubmit={(e) => {
              void handleRecoverySubmit(e);
            }}
          >
            <div className="auth-field">
              <label className="auth-label" htmlFor="recovery-code-input">
                Single-use Recovery Code
              </label>
              <input
                id="recovery-code-input"
                className="auth-input auth-mono"
                type="text"
                pattern="[A-Za-z0-9\-]{8,32}"
                maxLength={32}
                value={recoveryCode}
                onChange={(e) => { setRecoveryCode(e.target.value); }}
                placeholder="xxxx-xxxx-xxxx"
                required
                disabled={isVerifying}
                autoFocus
              />
            </div>
            <button
              type="submit"
              className="auth-submit-btn"
              disabled={isVerifying || recoveryCode.trim().length < 8}
              aria-busy={isVerifying}
            >
              {isVerifying ? 'Verifying...' : 'Verify recovery code'}
            </button>
          </form>
        </div>
      )}

      {onCancel && (
        <div className="auth-cancel-row">
          <button
            type="button"
            className="auth-copy-btn"
            onClick={() => {
              abortPendingAssertion();
              onCancel();
            }}
          >
            {cancelButtonLabel ?? 'Cancel and return to sign-in'}
          </button>
        </div>
      )}
    </div>
  );
}
