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

/** Identifies destructive admin scopes requiring prominent warnings. */
export function isDestructiveScope(scope: string): boolean {
  return scope.trim().toLowerCase() === 'admin:destructive';
}

/** Formats ISO expiry timestamp safely for display in consent metadata. */
export function formatExpiresAt(isoValue: string): string {
  const parsed = new Date(isoValue);
  if (Number.isNaN(parsed.getTime())) {
    return isoValue;
  }
  return parsed.toLocaleString(undefined, {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
  });
}

export interface WorkspaceProject {
  id: string;
  identifier: string;
  name?: string | undefined;
}

async function fetchWorkspaceProjects(): Promise<WorkspaceProject[]> {
  const res = await fetch('/api/v1/projects', {
    method: 'GET',
    headers: { Accept: 'application/json' },
    credentials: 'same-origin',
  });
  if (!res.ok) {
    throw new Error(`Unable to load workspace projects (HTTP ${String(res.status)}).`);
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
  const [scopeTierOptIn, setScopeTierOptIn] = useState<'workspace' | 'server' | null>(null);
  const [workspaceProjects, setWorkspaceProjects] = useState<WorkspaceProject[]>([]);
  const [projectsLoading, setProjectsLoading] = useState<boolean>(false);
  const [projectsError, setProjectsError] = useState<string | null>(null);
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

  const codeInputRef = useRef<HTMLInputElement | null>(null);
  const consentHeadingRef = useRef<HTMLHeadingElement | null>(null);
  const completionBoxRef = useRef<HTMLDivElement | null>(null);

  // Move focus cleanly when switching between lookup, consent, and completion states.
  useEffect(() => {
    if (completionStatus) {
      completionBoxRef.current?.focus();
    } else if (info) {
      consentHeadingRef.current?.focus();
    }
  }, [completionStatus, info]);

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

  const loadProjects = async (): Promise<void> => {
    setProjectsLoading(true);
    setProjectsError(null);
    try {
      const wsProjects = await fetchWorkspaceProjects();
      if (!isMountedRef.current) {
        return;
      }
      setWorkspaceProjects(wsProjects);
    } catch (err: unknown) {
      if (!isMountedRef.current) {
        return;
      }
      const errObj = err as { message?: string };
      setProjectsError(
        errObj.message ?? 'Unable to load workspace projects. Retry to select a project scope.',
      );
    } finally {
      if (isMountedRef.current) {
        setProjectsLoading(false);
      }
    }
  };

  const handleLookup = async (codeToLookup: string): Promise<void> => {
    /* v8 ignore next 3 - unreachable defensive guard when lookup UI is hidden by session guard */
    if (!isSessionAuthorized) {
      return;
    }
    setLoading(true);
    setErrorMessage(null);
    setProjectsError(null);
    setHasUrlPrefillNotice(false);
    try {
      const cachedProjects = workspaceProjectsRef.current;
      const projectsPromise =
        cachedProjects.length > 0
          ? Promise.resolve({ ok: true as const, projects: cachedProjects })
          : fetchWorkspaceProjects()
              .then((projects) => ({ ok: true as const, projects }))
              .catch((err: unknown) => ({ ok: false as const, err }));

      const [data, projResult] = await Promise.all([
        fetchDeviceCodeInfo(codeToLookup),
        projectsPromise,
      ]);
      if (!isMountedRef.current) {
        return;
      }
      if (projResult.ok) {
        if (cachedProjects.length === 0 && projResult.projects.length > 0) {
          setWorkspaceProjects(projResult.projects);
        }
        setProjectsError(null);
      } else {
        const errObj = projResult.err as { message?: string };
        setProjectsError(
          errObj.message ?? 'Unable to load workspace projects. Retry to select a project scope.',
        );
      }
      setInfo(data);
      // Strict least-privilege: keep scopes, projects, and tier opt-ins unselected by default.
      setSelectedScopes([]);
      setSelectedProjects([]);
      setScopeTierOptIn(null);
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

  const handleUseDifferentCode = (): void => {
    setInfo(null);
    setUserCode('');
    setSelectedScopes([]);
    setSelectedProjects([]);
    setScopeTierOptIn(null);
    setProjectsError(null);
    setErrorMessage(null);
    setHasUrlPrefillNotice(false);
    setInvalidCharNotice(null);
    setTimeout(() => {
      codeInputRef.current?.focus();
    }, 0);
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
      const payload = approved
        ? {
            user_code: info.user_code,
            approved: true,
            scopes: selectedScopes,
            allowed_projects: selectedProjects.length > 0 ? selectedProjects : undefined,
            ...(selectedProjects.length === 0 && scopeTierOptIn !== null
              ? { scope_tier_opt_in: scopeTierOptIn }
              : {}),
          }
        : {
            user_code: info.user_code,
            approved: false,
            scopes: undefined,
            allowed_projects: undefined,
          };
      const res = await submitDeviceActivation(payload);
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
    setScopeTierOptIn(null);
    setSelectedProjects((prev) =>
      prev.includes(project) ? prev.filter((p) => p !== project) : [...prev, project],
    );
  };

  const toggleTierOptIn = (tier: 'workspace' | 'server'): void => {
    setScopeTierOptIn((prev) => {
      const next = prev === tier ? null : tier;
      if (next !== null) {
        setSelectedProjects([]);
      }
      return next;
    });
  };

  const isAdminTarget =
    info?.requires_aal2 === true ||
    info?.surface === 'admin' ||
    (info?.resource ?? '').includes('/mcp/admin') ||
    selectedScopes.some((s) => isDestructiveScope(s));

  const isProjectBound = Boolean(info?.allowed_projects && info.allowed_projects.length > 0);
  const canOptInWorkspace = !isProjectBound && info?.can_opt_in_workspace_tier === true;
  const canOptInServer = !isProjectBound && info?.can_opt_in_server_tier === true;
  const hasAuthorizedTierOptIn =
    (scopeTierOptIn === 'workspace' && canOptInWorkspace) ||
    (scopeTierOptIn === 'server' && canOptInServer);

  const hasValidScope = selectedScopes.length >= 1;
  const hasValidTarget = selectedProjects.length >= 1 || hasAuthorizedTierOptIn;
  const canApprove = hasValidScope && hasValidTarget && !submitting;

  let approveValidationMessage: string | null = null;
  if (info && !hasValidScope && !hasValidTarget) {
    approveValidationMessage =
      'Select at least one scope and one project (or an authorized tier opt-in) to approve.';
  } else if (info && !hasValidScope) {
    approveValidationMessage = 'Select at least one scope to approve.';
  } else if (info && !hasValidTarget) {
    approveValidationMessage =
      canOptInWorkspace || canOptInServer
        ? 'Select at least one project or check an authorized all-project tier opt-in to approve.'
        : 'Select at least one project to approve this device code.';
  }

  const effectiveTierLabel = (() => {
    if (selectedProjects.length > 0) {
      return `PROJECT (${String(selectedProjects.length)} selected)`;
    }
    if (hasAuthorizedTierOptIn) {
      const activeTier = scopeTierOptIn === 'server' ? 'SERVER' : 'WORKSPACE';
      return `${activeTier} (all accessible projects)`;
    }
    const baseTier = info?.scope_tier ?? 'project';
    return `${baseTier.toUpperCase()} (selection required)`;
  })();

  const showTierWarning =
    info !== null &&
    (info.scope_tier === 'workspace' ||
      info.scope_tier === 'server' ||
      scopeTierOptIn === 'workspace' ||
      scopeTierOptIn === 'server');

  const displayProjects: WorkspaceProject[] = info
    ? info.allowed_projects && info.allowed_projects.length > 0
      ? info.allowed_projects.map((projId) => {
          const found = workspaceProjects.find((wp) => wp.id === projId);
          return found ?? { id: projId, identifier: projId };
        })
      : workspaceProjects
    : [];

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
              aria-live="polite"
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
              ref={completionBoxRef}
              tabIndex={-1}
              className="kb-device-status-box kb-device-status-success"
              role="status"
              aria-live="polite"
              data-testid="completion-approved"
            >
              <h2>Device Approved!</h2>
              <p>You may now return to your terminal or CLI tool.</p>
            </div>
          )}

          {isSessionAuthorized && completionStatus === 'denied' && (
            <div
              ref={completionBoxRef}
              tabIndex={-1}
              className="kb-device-status-box kb-device-status-denied"
              role="status"
              aria-live="polite"
              data-testid="completion-denied"
            >
              <h2>Device Request Denied</h2>
              <p>The authorization request was rejected. No tokens were issued.</p>
            </div>
          )}

          {isSessionAuthorized && !completionStatus && !info && (
            <div className="kb-device-input-group" aria-busy={loading}>
              {hasUrlPrefillNotice && (
                <div
                  className="kb-device-prefill-notice"
                  role="status"
                  aria-live="polite"
                  data-testid="prefill-confirmation-notice"
                >
                  Code pre-filled from link and scrubbed from browser history. Verify it matches
                  your terminal prompt, then click Verify &amp; Continue.
                </div>
              )}
              <label htmlFor="user-code-input" className="kb-device-input-label">
                Enter 8-Character Device Code:
              </label>
              <input
                ref={codeInputRef}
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
                aria-describedby={
                  invalidCharNotice ? 'user-code-helper user-code-input-notice' : 'user-code-helper'
                }
              />
              <p
                id="user-code-helper"
                className="kb-device-helper-caption"
                data-testid="user-code-helper"
              >
                Device codes consist of 8 consonants (BCDFGHJKLMNPQRSTVWXZ) in XXXX-XXXX format.
                Vowels and digits are excluded to avoid ambiguity.
              </p>
              {invalidCharNotice && (
                <div
                  id="user-code-input-notice"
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
                aria-busy={loading}
                onClick={() => {
                  void handleLookup(userCode);
                }}
              >
                {loading ? 'Verifying...' : 'Verify & Continue'}
              </button>
            </div>
          )}

          {isSessionAuthorized && !completionStatus && info && (
            <section
              className="kb-device-consent-section"
              data-testid="consent-section"
              aria-busy={submitting}
              aria-labelledby="device-consent-heading"
            >
              <div className="kb-device-consent-heading-row">
                <h2
                  id="device-consent-heading"
                  ref={consentHeadingRef}
                  tabIndex={-1}
                  className="kb-device-consent-heading"
                >
                  Review Device Request
                </h2>
                <button
                  type="button"
                  className="kb-device-reset-button"
                  data-testid="use-different-code-button"
                  disabled={submitting}
                  onClick={handleUseDifferentCode}
                >
                  Use a different code
                </button>
              </div>

              <div className="kb-device-app-info" data-testid="device-app-info">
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
                <div className="kb-device-app-row">
                  <span className="kb-device-app-prop-label">Effective Scope Tier:</span>
                  <span className="kb-device-app-prop-value" data-testid="effective-scope-tier">
                    {effectiveTierLabel}
                  </span>
                </div>
                <div className="kb-device-app-row">
                  <span className="kb-device-app-prop-label">Code Expires:</span>
                  <span className="kb-device-app-prop-value" data-testid="code-expires-at">
                    {formatExpiresAt(info.expires_at)}
                  </span>
                </div>
              </div>

              {showTierWarning && (
                <div
                  className="kb-device-tier-warning"
                  role="note"
                  data-testid="tier-warning-callout"
                >
                  <EmojiHint kind="warning" />
                  <span>
                    {(scopeTierOptIn ?? info.scope_tier) === 'server'
                      ? 'Server-tier access spans all workspaces and projects. Select specific projects unless server-wide CLI access is required.'
                      : 'Workspace-tier access spans all accessible projects in this workspace. Narrow to specific projects whenever possible.'}
                  </span>
                </div>
              )}

              {isAdminTarget && (
                <div className="kb-device-aal2-banner" role="note" data-testid="aal2-banner">
                  <EmojiHint kind="restricted" />
                  <span>
                    Admin Surface: Approval requires active AAL2 multi-factor authentication.
                  </span>
                </div>
              )}

              <p className="kb-device-least-privilege-note" data-testid="least-privilege-notice">
                Scopes, projects, and all-project tier opt-ins start unselected by default. Select
                only what this CLI requires.
              </p>

              {(() => {
                const readOnlyScopes = info.requested_scopes.filter((s) => !isSensitiveScope(s));
                const isReadOnlySelected =
                  readOnlyScopes.length > 0 &&
                  selectedScopes.length === readOnlyScopes.length &&
                  readOnlyScopes.every((s) => selectedScopes.includes(s));
                const allScopesSelected =
                  info.requested_scopes.length > 0 &&
                  info.requested_scopes.every((s) => selectedScopes.includes(s));
                return (
                  <fieldset className="kb-device-fieldset kb-device-scopes-group">
                    <div className="kb-device-group-header">
                      <legend className="kb-device-group-title">
                        Requested Scopes{' '}
                        <span className="kb-device-group-count" data-testid="scopes-selected-count">
                          ({selectedScopes.length} of {info.requested_scopes.length} selected)
                        </span>
                      </legend>
                      {info.requested_scopes.length > 0 && (
                        <div className="kb-device-group-actions">
                          {readOnlyScopes.length > 0 && (
                            <button
                              type="button"
                              className="kb-device-chip-button"
                              data-testid="select-readonly-scopes-button"
                              aria-pressed={isReadOnlySelected}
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
                    {info.requested_scopes.map((scope) => {
                      const destructive = isDestructiveScope(scope);
                      const sensitive = isSensitiveScope(scope);
                      return (
                        <div key={scope} className="kb-device-scope-option">
                          <label className="kb-device-checkbox-label">
                            <input
                              type="checkbox"
                              checked={selectedScopes.includes(scope)}
                              onChange={() => {
                                toggleScope(scope);
                              }}
                              data-testid={`scope-checkbox-${scope}`}
                              aria-describedby={destructive ? `scope-warn-${scope}` : undefined}
                            />
                            <span className="kb-device-scope-name">{scope}</span>
                            {destructive ? (
                              <span
                                className="kb-device-scope-badge-destructive"
                                data-testid={`scope-badge-${scope}`}
                              >
                                Destructive
                              </span>
                            ) : (
                              sensitive && (
                                <span
                                  className="kb-device-scope-badge-sensitive"
                                  data-testid={`scope-badge-${scope}`}
                                >
                                  Elevated
                                </span>
                              )
                            )}
                          </label>
                          {destructive && (
                            <p
                              id={`scope-warn-${scope}`}
                              className="kb-device-scope-warning"
                              data-testid={`scope-warning-${scope}`}
                            >
                              Warning: Allows permanent deletion and destructive administrative
                              actions.
                            </p>
                          )}
                        </div>
                      );
                    })}
                  </fieldset>
                );
              })()}

              {projectsError && !isProjectBound && (
                <div
                  className="kb-device-projects-error"
                  role="alert"
                  data-testid="projects-error-banner"
                >
                  <span>{projectsError}</span>
                  <button
                    type="button"
                    className="kb-device-retry-button"
                    data-testid="projects-retry-button"
                    disabled={projectsLoading}
                    aria-busy={projectsLoading}
                    onClick={() => {
                      void loadProjects();
                    }}
                  >
                    {projectsLoading ? 'Retrying...' : 'Retry'}
                  </button>
                </div>
              )}

              {displayProjects.length > 0 && (
                <fieldset className="kb-device-fieldset kb-device-projects-group">
                  <div className="kb-device-group-header">
                    <legend className="kb-device-group-title">
                      Project Narrowing{' '}
                      <span
                        className="kb-device-group-count"
                        data-testid="projects-selected-count"
                      >
                        ({selectedProjects.length} of {displayProjects.length} selected)
                      </span>
                    </legend>
                    <div className="kb-device-group-actions">
                      <button
                        type="button"
                        className="kb-device-chip-button"
                        data-testid="select-all-projects-button"
                        onClick={() => {
                          const allIds = displayProjects.map((p) => p.id);
                          const allSelected = allIds.every((id) => selectedProjects.includes(id));
                          setScopeTierOptIn(null);
                          setSelectedProjects(allSelected ? [] : allIds);
                        }}
                      >
                        {displayProjects.every((p) => selectedProjects.includes(p.id))
                          ? 'Clear'
                          : 'Select All'}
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
                </fieldset>
              )}

              {(canOptInWorkspace || canOptInServer) && (
                <fieldset className="kb-device-fieldset kb-device-tier-optin-group">
                  <div className="kb-device-group-header">
                    <legend className="kb-device-group-title">
                      All-Project Tier Opt-In (Authorized Only)
                    </legend>
                  </div>
                  {canOptInWorkspace && (
                    <label className="kb-device-checkbox-label">
                      <input
                        type="checkbox"
                        checked={scopeTierOptIn === 'workspace'}
                        onChange={() => {
                          toggleTierOptIn('workspace');
                        }}
                        data-testid="tier-optin-workspace"
                      />
                      <span>
                        Allow access to all accessible projects in this workspace (workspace tier)
                      </span>
                    </label>
                  )}
                  {canOptInServer && (
                    <label className="kb-device-checkbox-label">
                      <input
                        type="checkbox"
                        checked={scopeTierOptIn === 'server'}
                        onChange={() => {
                          toggleTierOptIn('server');
                        }}
                        data-testid="tier-optin-server"
                      />
                      <span>Allow server-wide access across all workspaces (server tier)</span>
                    </label>
                  )}
                </fieldset>
              )}

              {approveValidationMessage && (
                <p
                  id="device-approve-validation"
                  className="kb-device-validation-message"
                  data-testid="approve-validation-message"
                >
                  {approveValidationMessage}
                </p>
              )}

              <div className="kb-device-actions-row">
                <button
                  type="button"
                  className="kb-device-deny-button"
                  data-testid="deny-button"
                  disabled={submitting}
                  aria-busy={submitting}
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
                  disabled={!canApprove}
                  aria-busy={submitting}
                  aria-describedby={
                    approveValidationMessage ? 'device-approve-validation' : undefined
                  }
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
