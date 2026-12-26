// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import React, {
  useCallback,
  useEffect,
  useRef,
  useState,
  type JSX,
  type KeyboardEvent,
  type SyntheticEvent,
} from 'react';
import { apiFetch, isAal2StepUpCancelled } from '../../api/client';
import { ErrorHelpHint } from '../../components/help/ErrorHelpHint';
import { FieldHelpHint } from '../../components/help/FieldHelpHint';
import { Callout } from '../../components/ui/Callout';
import './OriginSecurityPolicyPanel.css';

export type MultiOriginPolicyMode = 'allow' | 'deny';

export interface DerivedOriginEntry {
  origin: string;
  rp_id: string;
  source: 'primary' | 'env' | 'admin';
  active: boolean;
}

export interface OriginPolicySnapshotPayload {
  policy: MultiOriginPolicyMode;
  primary_origin: string;
  primary_rp_id: string;
  env_extra_origins: string[];
  db_extra_origins: string[];
  active_extra_origins: string[];
  derived_origins: DerivedOriginEntry[];
  detected_origin: string;
  derived_rp_id: string;
  whitelist_match: boolean;
  rejection_reason?: string | null;
  fake_env_decoy_enabled?: boolean;
  persisted: boolean;
}

interface SystemSettingsApiResponse {
  enable_issue_export: boolean;
  enable_issue_import: boolean;
  deployment_mode: string;
  air_gap_mode: boolean;
  webauthn_multi_origin_policy: MultiOriginPolicyMode;
  extra_public_origins: string[];
  env_extra_origins: string[];
  active_extra_origins: string[];
  primary_origin: string;
  primary_rp_id: string;
  derived_origins: DerivedOriginEntry[];
  request_telemetry: {
    detected_origin: string;
    derived_rp_id: string;
    whitelist_match: boolean;
    rejection_reason?: string | null;
  };
  persisted: boolean;
}

export interface OriginSecurityPolicyPanelProps {
  mode: 'interactive' | 'readonly';
  diagnosticsOriginPolicy?: OriginPolicySnapshotPayload | null | undefined;
  onPolicyUpdated?: ((next: OriginPolicySnapshotPayload) => void) | undefined;
}

const IPV4_RE = /^(?:\d{1,3}\.){3}\d{1,3}$/;

export function validateClientOriginInput(raw: string): string | null {
  const trimmed = raw.trim();
  if (!trimmed) {
    return 'Enter an origin URL such as https://kanban.example.com.';
  }
  if (trimmed.includes('*')) {
    return 'Wildcards (*) are not permitted in WebAuthn extra public origins.';
  }
  let parsed: URL;
  try {
    parsed = new URL(trimmed);
  } catch {
    return 'Enter a valid bare origin URL (for example https://kanban.example.com).';
  }
  if (parsed.username || parsed.password) {
    return 'Origins must not contain userinfo credentials.';
  }
  if ((parsed.pathname && parsed.pathname !== '/') || parsed.search || parsed.hash) {
    return 'Provide a bare origin without a path, query string, or fragment.';
  }
  const hostname = parsed.hostname.toLowerCase();
  if (!hostname) {
    return 'Origin URL must include a valid DNS hostname.';
  }
  if (IPV4_RE.test(hostname) || hostname.includes(':') || (hostname.startsWith('[') && hostname.endsWith(']'))) {
    return 'Raw IPv4 and IPv6 addresses cannot be used as WebAuthn origins. Use a DNS hostname.';
  }
  if (parsed.protocol !== 'https:' && !(parsed.protocol === 'http:' && hostname === 'localhost')) {
    return 'Origins must use https:// (http:// is allowed only for localhost in standalone/dev mode).';
  }
  return null;
}

function normalizeSystemSettingsPayload(res: SystemSettingsApiResponse): OriginPolicySnapshotPayload {
  return {
    policy: res.webauthn_multi_origin_policy,
    primary_origin: res.primary_origin,
    primary_rp_id: res.primary_rp_id,
    env_extra_origins: res.env_extra_origins,
    db_extra_origins: res.extra_public_origins,
    active_extra_origins: res.active_extra_origins,
    derived_origins: res.derived_origins,
    detected_origin: res.request_telemetry.detected_origin,
    derived_rp_id: res.request_telemetry.derived_rp_id,
    whitelist_match: res.request_telemetry.whitelist_match,
    rejection_reason: res.request_telemetry.rejection_reason ?? null,
    persisted: res.persisted,
  };
}

export function OriginSecurityPolicyPanel({
  mode,
  diagnosticsOriginPolicy,
  onPolicyUpdated,
}: OriginSecurityPolicyPanelProps): JSX.Element {
  const [interactiveSnapshot, setInteractiveSnapshot] = useState<OriginPolicySnapshotPayload | null>(
    null,
  );
  const [loading, setLoading] = useState<boolean>(mode === 'interactive' && !diagnosticsOriginPolicy);
  const [saving, setSaving] = useState<boolean>(false);
  const [newOrigin, setNewOrigin] = useState<string>('');
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);
  const allowBtnRef = useRef<HTMLButtonElement | null>(null);
  const denyBtnRef = useRef<HTMLButtonElement | null>(null);

  const snapshot = interactiveSnapshot ?? diagnosticsOriginPolicy ?? null;

  const loadSettings = useCallback(async (isMounted?: { current: boolean }) => {
    if (mode !== 'interactive') return;
    try {
      const res = (await apiFetch('GET', '/api/v1/admin/system-settings' as never)) as SystemSettingsApiResponse;
      if (isMounted && !isMounted.current) return;
      setInteractiveSnapshot(normalizeSystemSettingsPayload(res));
      setErrorMsg(null);
    } catch (err: unknown) {
      if (isMounted && !isMounted.current) return;
      if (isAal2StepUpCancelled(err)) {
        return;
      }
      setErrorMsg(err instanceof Error ? err.message : 'Failed to load WebAuthn multi-origin policy.');
    } finally {
      if (!isMounted || isMounted.current) {
        setLoading(false);
      }
    }
  }, [mode]);

  useEffect(() => {
    if (mode !== 'interactive') return undefined;
    const mountedRef = { current: true };
    void Promise.resolve().then(() => loadSettings(mountedRef));
    return () => {
      mountedRef.current = false;
    };
  }, [mode, loadSettings]);

  const applyPolicyPatch = async (patch: {
    webauthn_multi_origin_policy?: MultiOriginPolicyMode;
    extra_public_origins?: string[];
  }): Promise<boolean> => {
    if (mode !== 'interactive') return false;
    setSaving(true);
    setErrorMsg(null);
    setStatusMsg(null);
    try {
      const res = (await apiFetch('PATCH', '/api/v1/admin/system-settings' as never, {
        body: JSON.stringify(patch),
        headers: { 'Content-Type': 'application/json' },
      })) as SystemSettingsApiResponse;
      const next = normalizeSystemSettingsPayload(res);
      setInteractiveSnapshot(next);
      onPolicyUpdated?.(next);
      setStatusMsg(
        next.policy === 'allow'
          ? 'Multi-origin WebAuthn policy set to Allow. Active allowlists synchronized.'
          : 'Multi-origin WebAuthn policy set to Deny. Non-primary origins blocked.',
      );
      return true;
    } catch (err: unknown) {
      if (isAal2StepUpCancelled(err)) {
        return false;
      }
      setErrorMsg(err instanceof Error ? err.message : 'Failed to update WebAuthn origin policy.');
      return false;
    } finally {
      setSaving(false);
    }
  };

  const handleTogglePolicy = (nextPolicy: MultiOriginPolicyMode): void => {
    if (mode !== 'interactive' || saving || snapshot?.policy === nextPolicy) return;
    void applyPolicyPatch({ webauthn_multi_origin_policy: nextPolicy });
  };

  const handlePolicyKeyDown = (
    e: KeyboardEvent<HTMLButtonElement>,
    currentOption: MultiOriginPolicyMode,
  ): void => {
    if (
      e.key !== 'ArrowLeft' &&
      e.key !== 'ArrowRight' &&
      e.key !== 'ArrowUp' &&
      e.key !== 'ArrowDown'
    ) {
      return;
    }
    e.preventDefault();
    const nextOption: MultiOriginPolicyMode = currentOption === 'allow' ? 'deny' : 'allow';
    const nextRef = nextOption === 'allow' ? allowBtnRef : denyBtnRef;
    nextRef.current?.focus();
    handleTogglePolicy(nextOption);
  };

  const handleAddOrigin = async (e: SyntheticEvent): Promise<void> => {
    e.preventDefault();
    if (mode !== 'interactive' || saving || !snapshot) return;
    const validationError = validateClientOriginInput(newOrigin);
    if (validationError) {
      setErrorMsg(validationError);
      return;
    }
    const parsed = new URL(newOrigin.trim());
    const canonical = `${parsed.protocol}//${parsed.host.toLowerCase()}`;
    if (canonical === snapshot.primary_origin || snapshot.env_extra_origins.includes(canonical)) {
      setErrorMsg(`Origin ${canonical} is already configured at the primary or environment tier.`);
      return;
    }
    if (snapshot.db_extra_origins.includes(canonical)) {
      setErrorMsg(`Origin ${canonical} is already in the admin whitelist.`);
      return;
    }
    const ok = await applyPolicyPatch({
      extra_public_origins: [...snapshot.db_extra_origins, canonical],
    });
    if (ok) {
      setNewOrigin('');
    }
  };

  const handleRemoveOrigin = (originToRemove: string): void => {
    if (mode !== 'interactive' || saving || !snapshot) return;
    const nextList = snapshot.db_extra_origins.filter((o) => o !== originToRemove);
    void applyPolicyPatch({ extra_public_origins: nextList });
  };

  const effectiveSnapshot = snapshot;
  const derivedMap = new Map<string, DerivedOriginEntry>(
    (effectiveSnapshot?.derived_origins ?? []).map((entry) => [`${entry.source}:${entry.origin}`, entry]),
  );

  return (
    <div className="osp-panel" data-testid="origin-security-policy-panel">
      <div className="osp-header-row">
        <div className="osp-header-title-wrap">
          <h3 id="osp-policy-heading" className="osp-title">
            WebAuthn Multi-Origin &amp; Passkey rpId Policy
          </h3>
          <FieldHelpHint
            title="WebAuthn Multi-Origin & Passkey rpId Policy"
            summary="Controls whether secondary public domains are authorized for WebAuthn Passkeys, CSRF, OIDC, WebSockets, and CSP connect-src alongside KB_PUBLIC_ORIGIN."
            validValues={[
              { label: 'Allow', description: 'Permits primary origin plus whitelisted environment and admin-authorized HTTPS origins.' },
              { label: 'Deny', description: 'Restricts WebAuthn passkeys strictly to the primary KB_PUBLIC_ORIGIN and rejects all extra origins with 403 WEBAUTHN_ORIGIN_NOT_ALLOWED.' },
            ]}
            caution="Modifying origin policy requires Server Admin authority and a fresh interactive AAL2 browser session."
            docHref="/docs/multi-card-authentication-studio#webauthn-multi-origin-rp-id"
            tabbable={true}
            testId="osp-policy-help"
          />
        </div>
        {mode === 'readonly' && (
          <span className="osp-badge osp-badge--neutral" data-testid="osp-readonly-badge">
            Read-Only (Server Admin required to edit)
          </span>
        )}
      </div>

      {loading && !effectiveSnapshot ? (
        <p className="osp-loading" data-testid="osp-loading">
          Loading multi-origin policy telemetry...
        </p>
      ) : null}

      {errorMsg ? (
        <div className="osp-alert osp-alert--error" role="alert" data-testid="osp-error-alert">
          <span>{errorMsg}</span>
          <ErrorHelpHint error={errorMsg} />
        </div>
      ) : null}

      {statusMsg ? (
        <Callout variant="tip" compact testId="osp-status-callout">
          <span>{statusMsg}</span>
        </Callout>
      ) : null}

      {effectiveSnapshot ? (
        <>
          {/* 4 Live Origin Telemetry Tiles */}
          <div className="osp-telemetry-grid" data-testid="osp-telemetry-grid">
            <div className="osp-telemetry-tile">
              <span className="osp-telemetry-label">Detected Request Origin</span>
              <code className="osp-telemetry-value" data-testid="osp-telemetry-detected-origin">
                {effectiveSnapshot.detected_origin || effectiveSnapshot.primary_origin}
              </code>
            </div>

            <div className="osp-telemetry-tile">
              <span className="osp-telemetry-label">Derived rpId</span>
              <code className="osp-telemetry-value" data-testid="osp-telemetry-derived-rpid">
                {effectiveSnapshot.derived_rp_id || effectiveSnapshot.primary_rp_id}
              </code>
            </div>

            <div className="osp-telemetry-tile">
              <span className="osp-telemetry-label">Multi-Origin Passkey Policy</span>
              <span
                className={`osp-badge ${
                  effectiveSnapshot.policy === 'allow' ? 'osp-badge--allow' : 'osp-badge--deny'
                }`}
                data-testid="osp-telemetry-policy"
              >
                {effectiveSnapshot.policy === 'allow' ? 'ALLOW' : 'DENY'}
              </span>
            </div>

            <div className="osp-telemetry-tile">
              <span className="osp-telemetry-label">Whitelist Match</span>
              <div className="osp-telemetry-match-wrap">
                <span
                  className={`osp-badge ${
                    effectiveSnapshot.whitelist_match ? 'osp-badge--allow' : 'osp-badge--deny'
                  }`}
                  data-testid="osp-telemetry-whitelist-match"
                >
                  {effectiveSnapshot.whitelist_match ? 'ALLOWED' : 'REJECTED'}
                </span>
                {!effectiveSnapshot.whitelist_match && effectiveSnapshot.rejection_reason ? (
                  <code className="osp-reason-code" data-testid="osp-telemetry-rejection-reason">
                    {effectiveSnapshot.rejection_reason}
                  </code>
                ) : null}
              </div>
            </div>
          </div>

          {/* Allow / Deny Segmented Policy Control */}
          <div className="osp-policy-control-row">
            <div className="osp-policy-control-meta">
              <span className="osp-section-label">Multi-Origin Passkey Access Control</span>
              <p className="osp-section-desc">
                {effectiveSnapshot.policy === 'allow'
                  ? 'Additional whitelisted public domains derive per-host WebAuthn rpIds and sync into CSRF, OIDC, WebSockets, and CSP.'
                  : 'Only the primary KB_PUBLIC_ORIGIN is allowed. Secondary domains are rejected with 403 WEBAUTHN_ORIGIN_NOT_ALLOWED.'}
              </p>
            </div>
            <div
              className="osp-segmented-group"
              role="radiogroup"
              aria-labelledby="osp-policy-heading"
            >
              <button
                ref={allowBtnRef}
                type="button"
                role="radio"
                aria-checked={effectiveSnapshot.policy === 'allow'}
                tabIndex={effectiveSnapshot.policy === 'allow' ? 0 : -1}
                disabled={mode !== 'interactive' || saving}
                className={`osp-seg-btn ${
                  effectiveSnapshot.policy === 'allow' ? 'osp-seg-btn--allow-active' : ''
                }`}
                data-testid="osp-policy-allow-btn"
                onClick={() => { handleTogglePolicy('allow'); }}
                onKeyDown={(e) => { handlePolicyKeyDown(e, 'allow'); }}
              >
                Allow
              </button>
              <button
                ref={denyBtnRef}
                type="button"
                role="radio"
                aria-checked={effectiveSnapshot.policy === 'deny'}
                tabIndex={effectiveSnapshot.policy === 'deny' ? 0 : -1}
                disabled={mode !== 'interactive' || saving}
                className={`osp-seg-btn ${
                  effectiveSnapshot.policy === 'deny' ? 'osp-seg-btn--deny-active' : ''
                }`}
                data-testid="osp-policy-deny-btn"
                onClick={() => { handleTogglePolicy('deny'); }}
                onKeyDown={(e) => { handlePolicyKeyDown(e, 'deny'); }}
              >
                Deny
              </button>
            </div>
          </div>

          {/* Environment-Pinned Origins (Read-only) */}
          <div className="osp-origins-section">
            <h4 className="osp-subhead">Environment-Pinned Origins (Read-Only)</h4>
            <ul className="osp-origin-list" data-testid="osp-env-origins-list">
              <li className="osp-origin-item" data-testid="osp-origin-primary">
                <div className="osp-origin-main">
                  <code className="osp-origin-url">{effectiveSnapshot.primary_origin}</code>
                  <span className="osp-badge osp-badge--primary">Primary</span>
                  <span className="osp-rpid-chip">
                    rpId: <code>{effectiveSnapshot.primary_rp_id}</code>
                  </span>
                </div>
                <span className="osp-badge osp-badge--allow">Active</span>
              </li>

              {effectiveSnapshot.env_extra_origins.map((origin) => {
                const info = derivedMap.get(`env:${origin}`);
                const isActive = info?.active ?? effectiveSnapshot.policy === 'allow';
                return (
                  <li key={origin} className="osp-origin-item" data-testid={`osp-env-origin-${origin}`}>
                    <div className="osp-origin-main">
                      <code className="osp-origin-url">{origin}</code>
                      <span className="osp-badge osp-badge--env">Env Pinned</span>
                      <span className="osp-rpid-chip">
                        rpId: <code>{info?.rp_id ?? effectiveSnapshot.primary_rp_id}</code>
                      </span>
                    </div>
                    <span
                      className={`osp-badge ${isActive ? 'osp-badge--allow' : 'osp-badge--muted'}`}
                    >
                      {isActive ? 'Active' : 'Inactive (Policy: Deny)'}
                    </span>
                  </li>
                );
              })}
            </ul>
            {effectiveSnapshot.env_extra_origins.length === 0 ? (
              <p className="osp-muted-hint" data-testid="osp-no-env-extras">
                No additional origins pinned in <code>KB_EXTRA_PUBLIC_ORIGINS</code>.
              </p>
            ) : null}
          </div>

          {/* Admin-Authorized Extra Public Origins */}
          <div className="osp-origins-section">
            <h4 className="osp-subhead">Admin-Authorized Extra Public Origins</h4>
            {effectiveSnapshot.db_extra_origins.length > 0 ? (
              <ul className="osp-origin-list" data-testid="osp-admin-origins-list">
                {effectiveSnapshot.db_extra_origins.map((origin, idx) => {
                  const info = derivedMap.get(`admin:${origin}`);
                  const isActive = info?.active ?? effectiveSnapshot.policy === 'allow';
                  return (
                    <li
                      key={origin}
                      className="osp-origin-item"
                      data-testid={`osp-admin-origin-${origin}`}
                    >
                      <div className="osp-origin-main">
                        <code className="osp-origin-url">{origin}</code>
                        <span className="osp-rpid-chip">
                          rpId: <code>{info?.rp_id ?? effectiveSnapshot.primary_rp_id}</code>
                        </span>
                        <span
                          className={`osp-badge ${
                            isActive ? 'osp-badge--allow' : 'osp-badge--muted'
                          }`}
                          data-testid={`osp-admin-origin-status-${String(idx)}`}
                        >
                          {isActive ? 'Active' : 'Inactive (Policy: Deny)'}
                        </span>
                      </div>
                      {mode === 'interactive' ? (
                        <button
                          type="button"
                          className="osp-remove-btn"
                          disabled={saving}
                          data-testid={`osp-remove-origin-${String(idx)}`}
                          onClick={() => { handleRemoveOrigin(origin); }}
                        >
                          Remove
                        </button>
                      ) : null}
                    </li>
                  );
                })}
              </ul>
            ) : (
              <p className="osp-muted-hint" data-testid="osp-no-admin-extras">
                No admin-authorized extra origins configured.
              </p>
            )}

            {mode === 'interactive' ? (
              <form
                className="osp-add-form"
                onSubmit={(e) => { void handleAddOrigin(e); }}
                data-testid="osp-add-origin-form"
              >
                <div className="osp-add-field">
                  <label htmlFor="osp-new-origin-input" className="osp-add-label">
                    Add Extra HTTPS Origin
                  </label>
                  <div className="osp-add-row">
                    <input
                      id="osp-new-origin-input"
                      type="url"
                      className="osp-add-input"
                      data-testid="osp-new-origin-input"
                      value={newOrigin}
                      onChange={(e) => { setNewOrigin(e.target.value); }}
                      placeholder="https://kanban.adamoutler.com"
                      disabled={saving}
                    />
                    <button
                      type="submit"
                      className="osp-add-btn"
                      data-testid="osp-add-origin-btn"
                      disabled={saving}
                    >
                      {saving ? 'Saving...' : 'Add Origin'}
                    </button>
                  </div>
                </div>
              </form>
            ) : null}
          </div>
        </>
      ) : null}
    </div>
  );
}
