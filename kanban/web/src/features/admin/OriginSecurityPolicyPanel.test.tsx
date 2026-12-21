// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import React from 'react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import {
  OriginSecurityPolicyPanel,
  validateClientOriginInput,
  type OriginPolicySnapshotPayload,
} from './OriginSecurityPolicyPanel';
import { apiFetch, Aal2StepUpCancelledError } from '../../api/client';

vi.mock('../../api/client', async () => {
  const actual = await vi.importActual<typeof import('../../api/client')>('../../api/client');
  return {
    ...actual,
    apiFetch: vi.fn(),
  };
});

const mockSystemSettingsAllow = {
  enable_issue_export: true,
  enable_issue_import: true,
  deployment_mode: 'production',
  air_gap_mode: false,
  webauthn_multi_origin_policy: 'allow' as 'allow' | 'deny',
  extra_public_origins: ['https://kanban.adamoutler.com'],
  env_extra_origins: ['https://env-san.example.org'],
  active_extra_origins: ['https://env-san.example.org', 'https://kanban.adamoutler.com'],
  primary_origin: 'https://k.hackedyour.info',
  primary_rp_id: 'k.hackedyour.info',
  derived_origins: [
    { origin: 'https://k.hackedyour.info', rp_id: 'k.hackedyour.info', source: 'primary' as const, active: true },
    { origin: 'https://env-san.example.org', rp_id: 'env-san.example.org', source: 'env' as const, active: true },
    { origin: 'https://kanban.adamoutler.com', rp_id: 'kanban.adamoutler.com', source: 'admin' as const, active: true },
  ],
  request_telemetry: {
    detected_origin: 'https://kanban.adamoutler.com',
    derived_rp_id: 'kanban.adamoutler.com',
    whitelist_match: true,
    rejection_reason: null as string | null,
  },
  persisted: true,
};

describe('OriginSecurityPolicyPanel', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('validates client origin inputs strictly (IPs, wildcards, paths, userinfo, non-localhost http)', () => {
    expect(validateClientOriginInput('')).toContain('Enter an origin URL');
    expect(validateClientOriginInput('https://*.adamoutler.com')).toContain('Wildcards');
    expect(validateClientOriginInput('not-a-url')).toContain('valid bare origin URL');
    expect(validateClientOriginInput('https://user:pass@kanban.adamoutler.com')).toContain('userinfo');
    expect(validateClientOriginInput('https://kanban.adamoutler.com/subpath')).toContain('without a path');
    expect(validateClientOriginInput('https://192.168.1.101')).toContain('Raw IPv4 and IPv6');
    expect(validateClientOriginInput('https://[::1]')).toContain('Raw IPv4 and IPv6');
    expect(validateClientOriginInput('http://kanban.adamoutler.com')).toContain('https://');
    expect(validateClientOriginInput('file:///')).toContain('valid DNS hostname');
    expect(validateClientOriginInput('http://localhost:8080')).toBeNull();
    expect(validateClientOriginInput('https://kanban.adamoutler.com')).toBeNull();
  });

  it('renders interactive telemetry, Allow/Deny radiogroup toggle, and add/remove origin lifecycle', async () => {
    let state = { ...mockSystemSettingsAllow };
    const onPolicyUpdated = vi.fn();

    vi.mocked(apiFetch).mockImplementation((method, _path, options) => {
      if (method === 'GET') {
        return Promise.resolve(state);
      }
      if (method === 'PATCH') {
        const body = JSON.parse((options as { body?: string } | undefined)?.body ?? '{}') as {
          webauthn_multi_origin_policy?: 'allow' | 'deny';
          extra_public_origins?: string[];
        };
        const nextPolicy = body.webauthn_multi_origin_policy ?? state.webauthn_multi_origin_policy;
        const nextExtras = body.extra_public_origins ?? state.extra_public_origins;
        state = {
          ...state,
          webauthn_multi_origin_policy: nextPolicy,
          extra_public_origins: nextExtras,
          active_extra_origins: nextPolicy === 'allow' ? [...state.env_extra_origins, ...nextExtras] : [],
          derived_origins: [
            { origin: 'https://k.hackedyour.info', rp_id: 'k.hackedyour.info', source: 'primary' as const, active: true },
            { origin: 'https://env-san.example.org', rp_id: 'env-san.example.org', source: 'env' as const, active: nextPolicy === 'allow' },
            ...nextExtras.map((orig) => ({
              origin: orig,
              rp_id: new URL(orig).hostname.toLowerCase(),
              source: 'admin' as const,
              active: nextPolicy === 'allow',
            })),
          ],
          request_telemetry: {
            detected_origin: 'https://kanban.adamoutler.com',
            derived_rp_id: 'kanban.adamoutler.com',
            whitelist_match: nextPolicy === 'allow',
            rejection_reason: nextPolicy === 'allow' ? null : 'MULTI_ORIGIN_POLICY_DENY',
          },
        };
        return Promise.resolve(state);
      }
      return Promise.resolve({});
    });

    render(
      <MemoryRouter>
        <OriginSecurityPolicyPanel mode="interactive" onPolicyUpdated={onPolicyUpdated} />
      </MemoryRouter>,
    );

    await waitFor(() => {
      expect(screen.getByTestId('osp-telemetry-detected-origin').textContent).toBe(
        'https://kanban.adamoutler.com',
      );
    });

    expect(screen.getByTestId('osp-telemetry-derived-rpid').textContent).toBe('kanban.adamoutler.com');
    expect(screen.getByTestId('osp-telemetry-policy').textContent).toBe('ALLOW');
    expect(screen.getByTestId('osp-telemetry-whitelist-match').textContent).toBe('ALLOWED');
    expect(screen.getByTestId('osp-origin-primary').textContent).toContain('k.hackedyour.info');
    expect(screen.getByTestId('osp-env-origin-https://env-san.example.org').textContent).toContain('Env Pinned');

    // Client validation blocks raw IP before issuing PATCH
    fireEvent.change(screen.getByTestId('osp-new-origin-input'), {
      target: { value: 'https://192.168.1.101' },
    });
    fireEvent.submit(screen.getByTestId('osp-add-origin-form'));
    await waitFor(() => {
      expect(screen.getByTestId('osp-error-alert').textContent).toContain('Raw IPv4');
    });

    // Duplicate primary / env origin blocked cleanly
    fireEvent.change(screen.getByTestId('osp-new-origin-input'), {
      target: { value: 'https://k.hackedyour.info' },
    });
    fireEvent.submit(screen.getByTestId('osp-add-origin-form'));
    await waitFor(() => {
      expect(screen.getByTestId('osp-error-alert').textContent).toContain('already configured');
    });

    // Duplicate admin origin blocked cleanly
    fireEvent.change(screen.getByTestId('osp-new-origin-input'), {
      target: { value: 'https://kanban.adamoutler.com' },
    });
    fireEvent.submit(screen.getByTestId('osp-add-origin-form'));
    await waitFor(() => {
      expect(screen.getByTestId('osp-error-alert').textContent).toContain('already in the admin whitelist');
    });

    // Add valid origin
    fireEvent.change(screen.getByTestId('osp-new-origin-input'), {
      target: { value: 'https://alt.adamoutler.com' },
    });
    fireEvent.submit(screen.getByTestId('osp-add-origin-form'));
    await waitFor(() => {
      expect(screen.getByTestId('osp-admin-origin-https://alt.adamoutler.com')).toBeDefined();
    });
    expect(onPolicyUpdated).toHaveBeenCalled();

    // Flip Allow -> Deny
    fireEvent.click(screen.getByTestId('osp-policy-deny-btn'));
    await waitFor(() => {
      expect(screen.getByTestId('osp-telemetry-policy').textContent).toBe('DENY');
    });
    expect(screen.getByTestId('osp-telemetry-whitelist-match').textContent).toBe('REJECTED');
    expect(screen.getByTestId('osp-telemetry-rejection-reason').textContent).toBe(
      'MULTI_ORIGIN_POLICY_DENY',
    );
    expect(screen.getByTestId('osp-admin-origin-status-0').textContent).toBe('Inactive (Policy: Deny)');

    // Flip Deny -> Allow
    fireEvent.click(screen.getByTestId('osp-policy-allow-btn'));
    await waitFor(() => {
      expect(screen.getByTestId('osp-telemetry-policy').textContent).toBe('ALLOW');
    });

    // Remove second origin
    fireEvent.click(screen.getByTestId('osp-remove-origin-1'));
    await waitFor(() => {
      expect(screen.queryByTestId('osp-admin-origin-https://alt.adamoutler.com')).toBeNull();
    });
  });

  it('handles PATCH errors and PATCH AAL2 step-up cancellation gracefully', async () => {
    vi.mocked(apiFetch)
      .mockResolvedValueOnce(mockSystemSettingsAllow)
      .mockRejectedValueOnce(new Error('PATCH_POLICY_FAILED'))
      .mockRejectedValueOnce(new Aal2StepUpCancelledError());

    render(
      <MemoryRouter>
        <OriginSecurityPolicyPanel mode="interactive" />
      </MemoryRouter>,
    );

    await waitFor(() => {
      expect(screen.getByTestId('osp-policy-deny-btn')).toBeDefined();
    });

    fireEvent.click(screen.getByTestId('osp-policy-deny-btn'));
    await waitFor(() => {
      expect(screen.getByTestId('osp-error-alert').textContent).toContain('PATCH_POLICY_FAILED');
    });

    fireEvent.click(screen.getByTestId('osp-policy-deny-btn'));
    await waitFor(() => {
      expect(vi.mocked(apiFetch)).toHaveBeenCalledTimes(3);
    });
    expect(screen.queryByTestId('osp-error-alert')).toBeNull();

    // Non-Error rejection in PATCH falls back to default message, keeping input on failed Add Origin
    vi.mocked(apiFetch).mockRejectedValueOnce('raw-patch-failure');
    fireEvent.change(screen.getByTestId('osp-new-origin-input'), {
      target: { value: 'https://fail-add.adamoutler.com' },
    });
    fireEvent.submit(screen.getByTestId('osp-add-origin-form'));
    await waitFor(() => {
      expect(screen.getByTestId('osp-error-alert').textContent).toContain(
        'Failed to update WebAuthn origin policy',
      );
    });
    expect(screen.getByTestId<HTMLInputElement>('osp-new-origin-input').value).toBe(
      'https://fail-add.adamoutler.com',
    );
  });

  it('covers non-Error GET rejection and no-op toggle on active policy', async () => {
    vi.mocked(apiFetch)
      .mockRejectedValueOnce('raw-get-failure')
      .mockResolvedValueOnce(mockSystemSettingsAllow);

    const { unmount } = render(
      <MemoryRouter>
        <OriginSecurityPolicyPanel mode="interactive" />
      </MemoryRouter>,
    );
    await waitFor(() => {
      expect(screen.getByTestId('osp-error-alert').textContent).toContain(
        'Failed to load WebAuthn multi-origin policy',
      );
    });
    unmount();

    render(
      <MemoryRouter>
        <OriginSecurityPolicyPanel mode="interactive" />
      </MemoryRouter>,
    );
    await waitFor(() => {
      expect(screen.getByTestId('osp-policy-allow-btn')).toBeDefined();
    });
    // Clicking already-active Allow does not dispatch PATCH
    fireEvent.click(screen.getByTestId('osp-policy-allow-btn'));
    expect(vi.mocked(apiFetch)).toHaveBeenCalledTimes(2);
  });

  it('renders readonly mode cleanly from diagnostics snapshot without editing buttons', () => {
    const diagPolicy: OriginPolicySnapshotPayload = {
      policy: 'deny',
      primary_origin: 'https://k.hackedyour.info',
      primary_rp_id: 'k.hackedyour.info',
      env_extra_origins: [],
      db_extra_origins: [],
      active_extra_origins: [],
      derived_origins: [
        { origin: 'https://k.hackedyour.info', rp_id: 'k.hackedyour.info', source: 'primary', active: true },
      ],
      detected_origin: 'https://unlisted.example',
      derived_rp_id: 'unlisted.example',
      whitelist_match: false,
      rejection_reason: 'ORIGIN_NOT_WHITELISTED',
      persisted: false,
    };

    render(
      <MemoryRouter>
        <OriginSecurityPolicyPanel mode="readonly" diagnosticsOriginPolicy={diagPolicy} />
      </MemoryRouter>,
    );

    expect(screen.getByTestId('osp-readonly-badge')).toBeDefined();
    expect(screen.getByTestId('osp-policy-allow-btn').hasAttribute('disabled')).toBe(true);
    expect(screen.getByTestId('osp-policy-deny-btn').hasAttribute('disabled')).toBe(true);
    expect(screen.queryByTestId('osp-add-origin-form')).toBeNull();
    expect(screen.getByTestId('osp-no-env-extras')).toBeDefined();
    expect(screen.getByTestId('osp-no-admin-extras')).toBeDefined();
  });

  it('renders readonly fallback values when derived_origins or detected telemetry are empty', () => {
    const diagSparse: OriginPolicySnapshotPayload = {
      policy: 'deny',
      primary_origin: 'https://k.hackedyour.info',
      primary_rp_id: 'k.hackedyour.info',
      env_extra_origins: ['https://env-only.example.org'],
      db_extra_origins: ['https://admin-only.example.org'],
      active_extra_origins: [],
      derived_origins: [],
      detected_origin: '',
      derived_rp_id: '',
      whitelist_match: false,
      rejection_reason: null,
      persisted: true,
    };

    render(
      <MemoryRouter>
        <OriginSecurityPolicyPanel mode="readonly" diagnosticsOriginPolicy={diagSparse} />
      </MemoryRouter>,
    );

    expect(screen.getByTestId('osp-telemetry-detected-origin').textContent).toBe('https://k.hackedyour.info');
    expect(screen.getByTestId('osp-telemetry-derived-rpid').textContent).toBe('k.hackedyour.info');
    expect(screen.getByTestId('osp-env-origin-https://env-only.example.org').textContent).toContain('Inactive (Policy: Deny)');
    expect(screen.getByTestId('osp-admin-origin-https://admin-only.example.org').textContent).toContain('Inactive (Policy: Deny)');
    expect(screen.queryByTestId('osp-remove-origin-0')).toBeNull();
  });

  it('handles GET/PATCH errors and AAL2 step-up cancellation gracefully', async () => {
    vi.mocked(apiFetch).mockRejectedValueOnce(new Error('WEBAUTHN_ORIGIN_NOT_ALLOWED'));

    render(
      <MemoryRouter>
        <OriginSecurityPolicyPanel mode="interactive" />
      </MemoryRouter>,
    );

    await waitFor(() => {
      expect(screen.getByTestId('osp-error-alert').textContent).toContain('WEBAUTHN_ORIGIN_NOT_ALLOWED');
    });

    vi.mocked(apiFetch).mockRejectedValueOnce(new Aal2StepUpCancelledError());
    render(
      <MemoryRouter>
        <OriginSecurityPolicyPanel mode="interactive" />
      </MemoryRouter>,
    );
    await waitFor(() => {
      expect(vi.mocked(apiFetch)).toHaveBeenCalledTimes(2);
    });
  });

  it('supports keyboard roving focus (ArrowRight/ArrowLeft) on Allow/Deny radiogroup and tabbable help hint', async () => {
    let state = { ...mockSystemSettingsAllow };

    vi.mocked(apiFetch).mockImplementation((method, _path, options) => {
      if (method === 'GET') {
        return Promise.resolve(state);
      }
      if (method === 'PATCH') {
        const body = JSON.parse((options as { body?: string } | undefined)?.body ?? '{}') as {
          webauthn_multi_origin_policy?: 'allow' | 'deny';
        };
        const nextPolicy = body.webauthn_multi_origin_policy ?? state.webauthn_multi_origin_policy;
        state = { ...state, webauthn_multi_origin_policy: nextPolicy };
        return Promise.resolve(state);
      }
      return Promise.resolve({});
    });

    render(
      <MemoryRouter>
        <OriginSecurityPolicyPanel mode="interactive" />
      </MemoryRouter>,
    );

    const allowBtn = await screen.findByTestId('osp-policy-allow-btn');
    const denyBtn = screen.getByTestId('osp-policy-deny-btn');
    const helpBtn = screen.getByTestId('osp-policy-help');

    expect(helpBtn.getAttribute('tabindex')).toBe('0');
    expect(allowBtn.getAttribute('tabindex')).toBe('0');
    expect(denyBtn.getAttribute('tabindex')).toBe('-1');

    // Non-arrow keys are ignored cleanly
    fireEvent.keyDown(allowBtn, { key: 'Enter' });
    expect(vi.mocked(apiFetch)).toHaveBeenCalledTimes(1);

    // ArrowRight moves focus to Deny and switches policy to deny
    allowBtn.focus();
    fireEvent.keyDown(allowBtn, { key: 'ArrowRight' });
    await waitFor(() => {
      expect(denyBtn.getAttribute('aria-checked')).toBe('true');
      expect(denyBtn.getAttribute('tabindex')).toBe('0');
      expect(allowBtn.getAttribute('tabindex')).toBe('-1');
      expect(document.activeElement).toBe(denyBtn);
    });

    // ArrowLeft moves focus back to Allow and switches policy to allow
    fireEvent.keyDown(denyBtn, { key: 'ArrowLeft' });
    await waitFor(() => {
      expect(allowBtn.getAttribute('aria-checked')).toBe('true');
      expect(allowBtn.getAttribute('tabindex')).toBe('0');
      expect(document.activeElement).toBe(allowBtn);
    });
  });
});
