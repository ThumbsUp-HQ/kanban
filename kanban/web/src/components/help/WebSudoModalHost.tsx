// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import React, { useState, useEffect, useLayoutEffect, useContext, type JSX } from 'react';
import { QueryClientContext } from '@tanstack/react-query';
import { apiClient, registerAal2StepUpHandler } from '../../api/client';
import { SecondFactorStep } from '../../features/auth/SecondFactorStep';
import type { MfaMethod } from '../../features/auth/authApi';
import { useFocusTrap } from '../../features/drawer/useFocusTrap';
import { StudioDocLink } from './StudioDocLink';
import './ErrorHelpHint.css';

/**
 * Periodically touches the AAL2 session while a form/drawer is dirty (KAN-404).
 * Prevents session expiry during prolonged form entry (e.g. typing LDAP DNs).
 */
export function useAal2DirtyKeepalive(isDirty: boolean): void {
  useEffect(() => {
    if (!isDirty) {
      return;
    }

    const touch = (): void => {
      void apiClient.post('/api/v1/auth/aal2/touch').catch(() => {
        // Non-blocking background keepalive probe
      });
    };

    // Immediate ping when becoming dirty
    touch();

    // Periodic ping every 45s while dirty
    const timer = setInterval(touch, 45_000);
    return () => {
      clearInterval(timer);
    };
  }, [isDirty]);
}

/**
 * Global WebSudo Modal Host (KAN-404).
 * Hosts the singleflight in-place AAL2 step-up challenge modal at z-index: 10050,
 * overlaid cleanly above any open drawers to preserve user inputs during request replay.
 */
export function WebSudoModalHost(): JSX.Element | null {
  const [isOpen, setIsOpen] = useState(false);
  const [challengeId, setChallengeId] = useState('aal2-stepup');
  const [methods, setMethods] = useState<MfaMethod[]>(['webauthn', 'totp']);
  const resolverRef = React.useRef<((success: boolean) => void) | null>(null);
  const modalRef = React.useRef<HTMLDivElement | null>(null);

  const queryClient = useContext(QueryClientContext) ?? null;

  useLayoutEffect(() => {
    registerAal2StepUpHandler((challenge) => {
      return new Promise<boolean>((resolve) => {
        setChallengeId(challenge.challengeId ?? 'aal2-stepup');
        setMethods(challenge.methods as MfaMethod[]);
        resolverRef.current = resolve;
        setIsOpen(true);
      });
    });

    const handleOpenEvent = (e: Event): void => {
      const custom = e as CustomEvent<{ challengeId?: string; methods?: MfaMethod[] } | undefined>;
      const detail = custom.detail;
      if (detail) {
        if (detail.challengeId) {
          setChallengeId(detail.challengeId);
        }
        if (detail.methods) {
          setMethods(detail.methods);
        }
      }
      setIsOpen(true);
    };

    window.addEventListener('kb:open-aal2-stepup', handleOpenEvent);

    return () => {
      registerAal2StepUpHandler(null);
      window.removeEventListener('kb:open-aal2-stepup', handleOpenEvent);
    };
  }, []);

  const handleSuccess = (): void => {
    setIsOpen(false);
    if (resolverRef.current) {
      resolverRef.current(true);
      resolverRef.current = null;
    }
    if (queryClient) {
      void queryClient.invalidateQueries();
    }
    window.dispatchEvent(new CustomEvent('kb:aal2-stepup-success'));
  };

  const handleCancel = (): void => {
    setIsOpen(false);
    if (resolverRef.current) {
      resolverRef.current(false);
      resolverRef.current = null;
    }
  };

  const handleSessionExpired = (): void => {
    setIsOpen(false);
    if (resolverRef.current) {
      resolverRef.current(false);
      resolverRef.current = null;
    }
    window.location.assign('/login');
  };

  // Keyboard navigation: Escape key dismissal, initial focus, focus restoration, and Tab focus trapping
  useFocusTrap(isOpen, modalRef, {
    autoFocus: true,
    restoreFocus: true,
    onEscape: handleCancel,
  });

  if (!isOpen) {
    return null;
  }

  return (
    <div
      ref={modalRef}
      className="kb-websudo-modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-labelledby="websudo-stepup-title"
      data-testid="websudo-stepup-modal"
      tabIndex={-1}
    >
      <div className="kb-websudo-modal-container">
        <header className="kb-websudo-modal-header">
          <h2 id="websudo-stepup-title" className="kb-websudo-modal-title">
            Admin Verification Required (AAL2)
          </h2>
          <p className="kb-websudo-modal-desc">
            Your 15-minute Admin 2FA verification window (AAL2) has expired or is required.
            Verify with your Passkey or Authenticator app to continue without losing your edits.
          </p>
          <div className="kb-websudo-modal-doc-link">
            <StudioDocLink
              href="/docs/multi-card-authentication-studio#websudo-replay-architecture"
              label="Admin Security Architecture ->"
              testId="websudo-doc-link"
            />
          </div>
        </header>
        <SecondFactorStep
          challengeId={challengeId}
          methods={methods}
          onSuccess={handleSuccess}
          onError={(err) => {
            window.dispatchEvent(
              new CustomEvent('kb:aal2-stepup-error', { detail: err }),
            );
          }}
          onSessionExpired={handleSessionExpired}
          onCancel={handleCancel}
          cancelButtonLabel="Cancel"
        />
        <button
          type="button"
          className="kb-websudo-modal-close-btn"
          onClick={handleCancel}
          aria-label="Close dialog"
          data-testid="websudo-close-btn"
        >
          <svg
            className="kb-websudo-modal-close-icon"
            viewBox="0 0 16 16"
            width="16"
            height="16"
            fill="none"
            stroke="currentColor"
            strokeWidth="2"
            strokeLinecap="round"
            strokeLinejoin="round"
            aria-hidden="true"
            focusable="false"
          >
            <line x1="3" y1="3" x2="13" y2="13" />
            <line x1="13" y1="3" x2="3" y2="13" />
          </svg>
        </button>
      </div>
    </div>
  );
}
