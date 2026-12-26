// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import React, { useState, useEffect, useRef, type JSX, type ChangeEvent } from 'react';
import { useLocation, useSearchParams } from 'react-router';
import {
  fetchDeviceCodeInfo,
  submitDeviceActivation,
  type DeviceCodeInfoResponse,
} from './oauthApi';
import { EmojiHint } from '../../components/emoji/EmojiHint';
import { formatDocumentTitle, useDocumentTitle } from '../../app/documentTitle';
import { isAal2StepUpCode } from '../../api/problem';
import { ErrorHelpHint } from '../../components/help/ErrorHelpHint';
import { StudioDocLink } from '../../components/help/StudioDocLink';
import { useSessionGuard } from '../auth/useSessionGuard';
import './DeviceActivatePage.css';

const BASE20_CHARS = 'BCDFGHJKLMNPQRSTVWXZ';
const MAX_USER_CODE_RAW_LEN = 64;

/** Formats raw input into consonant-only XXXX-XXXX device code format. */
export function formatUserCodeInput(raw: string): string {
  const bounded = raw.slice(0, MAX_USER_CODE_RAW_LEN);
  const cleaned = bounded
    .toUpperCase()
    .split('')
    .filter((ch) => BASE20_CHARS.includes(ch))
    .join('');
  if (cleaned.length <= 4) {
    return cleaned;
  }
  return `${cleaned.slice(0, 4)}-${cleaned.slice(4, 8)}`;
}

/**
 * Identifies privileged or state-mutating OAuth scopes that must stay opt-in.
 */
export function isSensitiveScope(scope: string): boolean {
  const normalized = scope.trim().toLowerCase();
  if (normalized === 'read') {
    return false;
  }
  return !(normalized.endsWith(':read') && !normalized.startsWith('admin:'));
}

export interface WorkspaceProject {
  id: string;
  identifier: string;
  name?: string | undefined;
}

async function fetchWorkspaceProjects(): Promise<WorkspaceProject[]> {
  try {
    const res = await fetch('/api/v1/projects', {
      method: 'GET',
      headers: { Accept: 'application/json' },
      credentials: 'same-origin',
    });
    if (!res.ok) {
      return [];
    }
    const data = (await res.json()) as
      | { items?: { id?: string; identifier?: string; key?: string; name?: string }[] }
      | { id?: string; identifier?: string; key?: string; name?: string }[];
    const items = Array.isArray(data) ? data : (data.items ?? []);
    return items
      .map(
        (p): WorkspaceProject => ({
          id: p.id ?? p.key ?? p.identifier ?? '',
          identifier: p.identifier ?? p.key ?? p.id ?? '',
          name: p.name,
        }),
      )
      .filter((p) => Boolean(p.id));
  } catch {
    return [];
  }
}

export function DeviceActivatePage(): JSX.Element {
  useDocumentTitle(formatDocumentTitle(['Device Activation']));
  const sessionGuard = useSessionGuard({ enabled: true, requireSession: true });
  const isSessionAuthorized =
    sessionGuard.status === 'authenticated' &&
    sessionGuard.authenticated !== false &&
    !sessionGuard.mfaPending &&
    sessionGuard.initialized !== false;
  const location = useLocation();
  const [searchParams, setSearchParams] = useSearchParams();
  const [userCode, setUserCode] = useState<string>(() =>
    formatUserCodeInput(searchParams.get('user_code') ?? ''),
  );
  const [hasUrlPrefillNotice, setHasUrlPrefillNotice] = useState<boolean>(
    () => formatUserCodeInput(searchParams.get('user_code') ?? '').length > 0,
  );
  const [info, setInfo] = useState<DeviceCodeInfoResponse | null>(null);
  const [loading, setLoading] = useState<boolean>(false);
  const [submitting, setSubmitting] = useState<boolean>(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [completionStatus, setCompletionStatus] = useState<'approved' | 'denied' | null>(null);
  const [selectedScopes, setSelectedScopes] = useState<string[]>([]);
  const [selectedProjects, setSelectedProjects] = useState<string[]>([]);
  const [workspaceProjects, setWorkspaceProjects] = useState<WorkspaceProject[]>([]);
  const workspaceProjectsRef = useRef<WorkspaceProject[]>([]);
  useEffect(() => {
    workspaceProjectsRef.current = workspaceProjects;
  }, [workspaceProjects]);
  const isMountedRef = useRef<boolean>(true);
  useEffect(() => {
    isMountedRef.current = true;
    return () => {
      isMountedRef.current = false;
    };
  }, []);
  const [invalidCharNotice, setInvalidCharNotice] = useState<string | null>(null);

  // Security Invariant (SEC-WEBAUTH-002): Scrub ?user_code= from URL history
  // immediately on load and never auto-trigger consent lookup without explicit user click.
  useEffect(() => {
    if (!searchParams.has('user_code')) {
      return;
    }

    const nextParams = new URLSearchParams(searchParams);
    nextParams.delete('user_code');
    const nextQuery = nextParams.toString();

    /* v8 ignore start */
    if (typeof window !== 'undefined' && typeof window.history.replaceState === 'function') {
      const currentUrl = new URL(window.location.href);
      if (currentUrl.searchParams.has('user_code')) {
        currentUrl.searchParams.delete('user_code');
        const scrubbedBrowserUrl = `${currentUrl.pathname}${currentUrl.search}${currentUrl.hash}`;
        window.history.replaceState(window.history.state, '', scrubbedBrowserUrl);
      } else {
        const cleanQuery = nextQuery ? `?${nextQuery}` : '';
        const scrubbedRouteUrl = `${location.pathname}${cleanQuery}${location.hash}`;
        window.history.replaceState(window.history.state, '', scrubbedRouteUrl);
      }
    }
    /* v8 ignore stop */
    setSearchParams(nextQuery ? nextParams : {}, { replace: true });
  }, [location.hash, location.pathname, searchParams, setSearchParams]);

  const handleLookup = async (codeToLookup: string): Promise<void> => {
    /* v8 ignore next 3 - unreachable defensive guard when lookup UI is hidden by session guard */
    if (!isSessionAuthorized) {
      return;
    }
    setLoading(true);
    setErrorMessage(null);
    setHasUrlPrefillNotice(false);
    try {
      const cachedProjects = workspaceProjectsRef.current;
      const [data, wsProjects] = await Promise.all([
        fetchDeviceCodeInfo(codeToLookup),
        cachedProjects.length > 0
          ? Promise.resolve(cachedProjects)
          : fetchWorkspaceProjects(),
      ]);
      if (!isMountedRef.current) {
        return;
      }
      if (cachedProjects.length === 0 && wsProjects.length > 0) {
        setWorkspaceProjects(wsProjects);
      }
      setInfo(data);
      // Strict least-privilege: do not blindly pre-select sensitive scopes or workspace projects.
      setSelectedScopes([]);
      setSelectedProjects([]);
    } catch (err: unknown) {
      if (!isMountedRef.current) {
        return;
      }
      const errObj = err as { code?: string; message?: string };
      if (errObj.code === 'RATE_LIMIT_EXCEEDED') {
        setErrorMessage('Too many attempts. Please wait 5 minutes before trying again.');
      } else if (errObj.code === 'EXPIRED_CODE') {
        setErrorMessage('This user code has expired. Please initiate device login again.');
      } else if (errObj.code === 'ALREADY_PROCESSED') {
        setErrorMessage('This device code has already been approved or denied.');
      } else {
        setErrorMessage(errObj.message ?? 'Invalid code or code not found.');
      }
      setInfo(null);
    } finally {
      if (isMountedRef.current) {
        setLoading(false);
      }
    }
  };

  const handleCodeChange = (e: ChangeEvent<HTMLInputElement>): void => {
    const raw = e.target.value;
    const hasVowelsOrDigits = /[AEIOU0-9]/i.test(raw);
    if (hasVowelsOrDigits) {
      setInvalidCharNotice(
        'Vowels (A, E, I, O, U) and numbers are not used in device codes. Only consonants are accepted.',
      );
    } else {
      setInvalidCharNotice(null);
    }
    const formatted = formatUserCodeInput(raw);
    setUserCode(formatted);
    setErrorMessage(null);
  };

  const handleDecision = async (approved: boolean): Promise<void> => {
    /* v8 ignore next 3 - unreachable defensive guard when no info or unauthenticated */
    if (!info || !isSessionAuthorized) {
      return;
    }
    setSubmitting(true);
    setErrorMessage(null);
    try {
      const res = await submitDeviceActivation({
        user_code: info.user_code,
        approved,
        scopes: approved ? selectedScopes : undefined,
        allowed_projects: approved ? selectedProjects : undefined,
      });
      if (isMountedRef.current) {
        setCompletionStatus(res.status);
      }
    } catch (err: unknown) {
      if (!isMountedRef.current) {
        return;
      }
      const errObj = err as { code?: string; message?: string };
      if (isAal2StepUpCode(errObj.code)) {
        setErrorMessage(
          'AAL2 Passkey or TOTP verification required to approve /mcp/admin access.',
        );
      } else {
        setErrorMessage(errObj.message ?? 'An error occurred while processing approval.');
      }
    } finally {
      if (isMountedRef.current) {
        setSubmitting(false);
      }
    }
  };

  const toggleScope = (scope: string): void => {
    setSelectedScopes((prev) =>
      prev.includes(scope) ? prev.filter((s) => s !== scope) : [...prev, scope],
    );
  };

  const toggleProject = (project: string): void => {
    setSelectedProjects((prev) =>
      prev.includes(project) ? prev.filter((p) => p !== project) : [...prev, project],
    );
  };

  const isAdminTarget = info?.surface === 'admin' || (info?.resource ?? '').includes('/mcp/admin');

  return (
    <>
      <a href="#main" className="kb-skip-link">
        Skip to content
      </a>
      <main
        id="main"
        tabIndex={-1}
        className="kb-device-activate-layout"
        data-testid="device-activate-layout"
      >
        <div className="kb-device-activate-card">
        <header className="kb-device-activate-header">
          <div className="kb-device-activate-header-top">
            <h1 className="kb-device-activate-title">Connect CLI Device</h1>
            <StudioDocLink
              href="/docs/studio-configuration-reference#rfc-8628-activate-device-flow-and-bulk-purge"
              title="RFC 8628 Device Flow Documentation"
              testId="device-activate-doc-link"
              className="kb-studio-doc-link kb-device-activate-doc-link"
            />
          </div>
          <p className="kb-device-activate-subtitle">
            Approve headless CLI or bot access with explicit resource boundaries.
          </p>
        </header>

        {!isSessionAuthorized && (
          <div
            className="kb-device-status-box kb-device-session-checking"
            role="status"
            data-testid="session-guard-pending"
          >
            <p>Verifying your authenticated session...</p>
          </div>
        )}

        {isSessionAuthorized && errorMessage && (
          <div className="kb-device-error-banner" role="alert" data-testid="error-banner">
            <span>{errorMessage}</span>
            <ErrorHelpHint error={errorMessage} />
          </div>
        )}

        {isSessionAuthorized && completionStatus === 'approved' && (
          <div
            className="kb-device-status-box kb-device-status-success"
            data-testid="completion-approved"
          >
            <h2>Device Approved!</h2>
            <p>You may now return to your terminal or CLI tool.</p>
          </div>
        )}

        {isSessionAuthorized && completionStatus === 'denied' && (
          <div
            className="kb-device-status-box kb-device-status-denied"
            data-testid="completion-denied"
          >
            <h2>Device Request Denied</h2>
            <p>The authorization request was rejected. No tokens were issued.</p>
          </div>
        )}

        {isSessionAuthorized && !completionStatus && !info && (
          <div className="kb-device-input-group">
            {hasUrlPrefillNotice && (
              <div
                className="kb-device-prefill-notice"
                role="status"
                data-testid="prefill-confirmation-notice"
              >
                Code pre-filled from link and scrubbed from browser history. Verify it matches your terminal prompt, then click Verify &amp; Continue.
              </div>
            )}
            <label htmlFor="user-code-input" className="kb-device-input-label">
              Enter 8-Character Device Code:
            </label>
            <input
              id="user-code-input"
              data-testid="user-code-input"
              type="text"
              className="kb-device-code-input"
              placeholder="XXXX-XXXX"
              maxLength={9}
              value={userCode}
              onChange={handleCodeChange}
              autoComplete="off"
              autoFocus
            />
            <p className="kb-device-helper-caption" data-testid="user-code-helper">
              Device codes consist of 8 consonants (BCDFGHJKLMNPQRSTVWXZ) in XXXX-XXXX format. Vowels and digits are excluded to avoid ambiguity.
            </p>
            {invalidCharNotice && (
              <div
                className="kb-device-input-notice"
                role="status"
                aria-live="polite"
                data-testid="user-code-input-notice"
              >
                {invalidCharNotice}
              </div>
            )}
            <button
              type="button"
              className="kb-device-lookup-button"
              data-testid="lookup-button"
              disabled={userCode.length < 9 || loading}
              onClick={() => {
                void handleLookup(userCode);
              }}
            >
              {loading ? 'Verifying...' : 'Verify & Continue'}
            </button>
          </div>
        )}

        {isSessionAuthorized && !completionStatus && info && (
          <section className="kb-device-consent-section" data-testid="consent-section">
            <div className="kb-device-app-info">
              <div className="kb-device-app-row">
                <span className="kb-device-app-prop-label">Client Name:</span>
                <span className="kb-device-app-prop-value" data-testid="client-name">
                  {info.client_name}
                </span>
              </div>
              <div className="kb-device-app-row">
                <span className="kb-device-app-prop-label">User Code:</span>
                <span className="kb-device-app-prop-value" data-testid="verified-code">
                  {info.user_code}
                </span>
              </div>
              <div className="kb-device-app-row">
                <span className="kb-device-app-prop-label">Target Resource:</span>
                <span className="kb-device-app-prop-value" data-testid="resource-target">
                  {info.resource}
                </span>
              </div>
              <div className="kb-device-app-row">
                <span className="kb-device-app-prop-label">Access Domain:</span>
                <span className="kb-device-app-prop-value">
                  <EmojiHint kind="access" /> {info.surface.toUpperCase()}
                </span>
              </div>
            </div>

            {isAdminTarget && (
              <div className="kb-device-aal2-banner" data-testid="aal2-banner">
                <EmojiHint kind="restricted" />
                <span>
                  Admin Surface: Approval requires active AAL2 multi-factor authentication.
                </span>
              </div>
            )}

            <p className="kb-device-least-privilege-note" data-testid="least-privilege-notice">
              Scopes and projects start unselected by default. Select only what this CLI requires.
            </p>

            {(() => {
              const readOnlyScopes = info.requested_scopes.filter((s) => !isSensitiveScope(s));
              const allScopesSelected =
                info.requested_scopes.length > 0 &&
                info.requested_scopes.every((s) => selectedScopes.includes(s));
              return (
                <div className="kb-device-scopes-group">
                  <div className="kb-device-group-header">
                    <div className="kb-device-group-title">Requested Scopes:</div>
                    {info.requested_scopes.length > 0 && (
                      <div className="kb-device-group-actions">
                        {readOnlyScopes.length > 0 && (
                          <button
                            type="button"
                            className="kb-device-chip-button"
                            data-testid="select-readonly-scopes-button"
                            onClick={() => {
                              setSelectedScopes(readOnlyScopes);
                            }}
                          >
                            Read-Only
                          </button>
                        )}
                        <button
                          type="button"
                          className="kb-device-chip-button"
                          data-testid="select-all-scopes-button"
                          onClick={() => {
                            setSelectedScopes(allScopesSelected ? [] : [...info.requested_scopes]);
                          }}
                        >
                          {allScopesSelected ? 'Clear' : 'Select All'}
                        </button>
                      </div>
                    )}
                  </div>
                  {info.requested_scopes.map((scope) => (
                    <label key={scope} className="kb-device-checkbox-label">
                      <input
                        type="checkbox"
                        checked={selectedScopes.includes(scope)}
                        onChange={() => {
                          toggleScope(scope);
                        }}
                        data-testid={`scope-checkbox-${scope}`}
                      />
                      <span>{scope}</span>
                      {isSensitiveScope(scope) && (
                        <span className="kb-device-scope-badge-sensitive">Elevated</span>
                      )}
                    </label>
                  ))}
                </div>
              );
            })()}

            {(() => {
              const displayProjects: WorkspaceProject[] =
                info.allowed_projects && info.allowed_projects.length > 0
                  ? info.allowed_projects.map((projId) => {
                      const found = workspaceProjects.find((wp) => wp.id === projId);
                      return found ?? { id: projId, identifier: projId };
                    })
                  : workspaceProjects;
              if (displayProjects.length === 0) {
                return null;
              }
              const displayProjectIds = displayProjects.map((p) => p.id);
              const allProjectsSelected = displayProjectIds.every((id) =>
                selectedProjects.includes(id),
              );
              return (
                <div className="kb-device-projects-group">
                  <div className="kb-device-group-header">
                    <div className="kb-device-group-title">Project Narrowing:</div>
                    <div className="kb-device-group-actions">
                      <button
                        type="button"
                        className="kb-device-chip-button"
                        data-testid="select-all-projects-button"
                        onClick={() => {
                          setSelectedProjects(allProjectsSelected ? [] : displayProjectIds);
                        }}
                      >
                        {allProjectsSelected ? 'Clear' : 'Select All'}
                      </button>
                    </div>
                  </div>
                  {displayProjects.map((proj) => (
                    <label key={proj.id} className="kb-device-checkbox-label">
                      <input
                        type="checkbox"
                        checked={selectedProjects.includes(proj.id)}
                        onChange={() => {
                          toggleProject(proj.id);
                        }}
                        data-testid={`project-checkbox-${proj.id}`}
                      />
                      <span>Project: {proj.identifier}</span>
                    </label>
                  ))}
                </div>
              );
            })()}

            <div className="kb-device-actions-row">
              <button
                type="button"
                className="kb-device-deny-button"
                data-testid="deny-button"
                disabled={submitting}
                onClick={() => {
                  void handleDecision(false);
                }}
              >
                Deny
              </button>
              <button
                type="button"
                className="kb-device-approve-button"
                data-testid="approve-button"
                disabled={submitting || selectedScopes.length === 0}
                onClick={() => {
                  void handleDecision(true);
                }}
              >
                {submitting ? 'Approving...' : 'Approve'}
              </button>
            </div>
          </section>
        )}
      </div>
    </main>
    </>
  );
}
