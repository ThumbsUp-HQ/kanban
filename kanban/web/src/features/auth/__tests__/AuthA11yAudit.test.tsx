// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import React from 'react';
import fs from 'node:fs';
import path from 'node:path';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { AuthCardButton } from '../AuthCardButton';
import { LocalAdminDisclosure } from '../LocalAdminDisclosure';
import { LdapLoginForm } from '../LdapLoginForm';
import { LoginPage } from '../LoginPage';
import { SetupClaimPage } from '../SetupClaimPage';
import { SecondFactorStep } from '../SecondFactorStep';
import * as authApi from '../authApi';
import * as webauthnMod from '../webauthn';
import type { AuthCard } from '../authApi';

const SRC_ROOT = path.resolve(import.meta.dirname, '../../..');

describe('KAN-908 WCAG 2.2 AA Auth & Target Size Remediation', () => {
  const oidcCard: AuthCard = {
    id: 'card-oidc',
    slug: 'okta-sso',
    provider_kind: 'OIDC',
    display_name: 'Okta Workforce',
    button_subtext: 'Corporate SAML & OIDC',
    icon_preset: 'building',
  };

  const ldapCard: AuthCard = {
    id: 'card-ldap',
    slug: 'corp-ldap',
    provider_kind: 'LDAP',
    display_name: 'Directory LDAP',
    button_subtext: 'Bind with corporate credentials',
    icon_preset: 'lock',
  };

  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it('AuthCardButton exposes visible display name, subtext, and Primary badge without contradicting aria-label (WCAG 2.5.3)', () => {
    render(<AuthCardButton card={oidcCard} isPrimary={true} />);

    const btn = screen.getByRole('button', {
      name: /Continue with Okta Workforce Corporate SAML & OIDC Primary/i,
    });
    expect(btn.getAttribute('aria-label')).toBeNull();
    expect(btn.querySelector('.sr-only')?.textContent).toBe('Continue with ');

    const { unmount } = render(
      <AuthCardButton card={ldapCard} isPrimary={false} isLdapExpanded={false} />,
    );
    const ldapBtn = screen.getByRole('button', {
      name: /Sign in with Directory LDAP Bind with corporate credentials/i,
    });
    expect(ldapBtn.getAttribute('aria-label')).toBeNull();
    unmount();
  });

  it('LocalAdminDisclosure and LdapLoginForm password toggles expose aria-pressed and password context', () => {
    const { unmount: unmountLocal } = render(
      <LocalAdminDisclosure onSuccess={vi.fn()} onError={vi.fn()} />,
    );

    fireEvent.click(
      screen.getByRole('button', { name: /Sign in with Local Admin \+ Passkey \/ TOTP/i }),
    );

    const localToggle = screen.getByRole('button', { name: 'Show password' });
    expect(localToggle.getAttribute('aria-pressed')).toBe('false');

    fireEvent.click(localToggle);
    const localHide = screen.getByRole('button', { name: 'Hide password' });
    expect(localHide.getAttribute('aria-pressed')).toBe('true');
    unmountLocal();

    const { unmount } = render(
      <LdapLoginForm
        card={ldapCard}
        formId="ldap-panel-test"
        onSuccess={vi.fn()}
        onError={vi.fn()}
        onCollapse={vi.fn()}
      />,
    );

    const ldapToggle = screen.getByRole('button', { name: 'Show password' });
    expect(ldapToggle.getAttribute('aria-pressed')).toBe('false');
    fireEvent.click(ldapToggle);
    expect(screen.getByRole('button', { name: 'Hide password' }).getAttribute('aria-pressed')).toBe(
      'true',
    );
    unmount();
  });

  it('LoginPage and SetupClaimPage render skip link outside <main id="main"> and format 👍kanban title', async () => {
    vi.spyOn(authApi, 'fetchAuthCards').mockResolvedValue({ cards: [oidcCard] });
    vi.spyOn(authApi, 'fetchSessionInfo').mockResolvedValue({
      authenticated: false,
      mfa_pending: false,
    });

    const { container: loginContainer, unmount: unmountLogin } = render(
      <MemoryRouter initialEntries={['/login']}>
        <LoginPage />
      </MemoryRouter>,
    );

    await waitFor(() => {
      expect(document.title).toBe('Login - 👍kanban');
    });

    const loginMain = loginContainer.querySelector('main#main');
    const loginSkip = loginContainer.querySelector('a.kb-skip-link');
    expect(loginMain).not.toBeNull();
    expect(loginSkip).not.toBeNull();
    expect(loginMain?.contains(loginSkip)).toBe(false);
    unmountLogin();

    const { container: setupContainer, unmount: unmountSetup } = render(
      <MemoryRouter initialEntries={['/setup?token=valid-setup-token']}>
        <SetupClaimPage />
      </MemoryRouter>,
    );

    await waitFor(() => {
      expect(document.title).toBe('Setup - 👍kanban');
    });

    const setupMain = setupContainer.querySelector('main#main');
    const setupSkip = setupContainer.querySelector('a.kb-skip-link');
    expect(setupMain).not.toBeNull();
    expect(setupSkip).not.toBeNull();
    expect(setupMain?.contains(setupSkip)).toBe(false);
    unmountSetup();
  });

  it('SecondFactorStep and SetupClaimPage Step 2 wire tablist/tabpanel ARIA ids, aria-controls, aria-labelledby, and roving tabindex', async () => {
    vi.spyOn(webauthnMod, 'isWebAuthnSupported').mockReturnValue(true);

    const { unmount } = render(
      <SecondFactorStep
        challengeId="kan908-mfa"
        methods={['webauthn', 'totp', 'recovery']}
        onSuccess={vi.fn()}
        onError={vi.fn()}
        onSessionExpired={vi.fn()}
      />,
    );

    const tabs = screen.getAllByRole('tab');
    expect(tabs.length).toBe(3);
    expect(tabs[0]?.id).toBe('mfa-tab-webauthn');
    expect(tabs[0]?.getAttribute('aria-controls')).toBe('mfa-active-tabpanel');

    const panel = screen.getByRole('tabpanel');
    expect(panel.id).toBe('mfa-active-tabpanel');
    expect(panel.getAttribute('aria-labelledby')).toBe('mfa-tab-webauthn');

    if (tabs[0]) {
      tabs[0].focus();
      fireEvent.keyDown(tabs[0], { key: 'ArrowRight' });
    }
    expect(screen.getByRole('tabpanel').getAttribute('aria-labelledby')).toBe('mfa-tab-totp');
    unmount();

    // SetupClaimPage Step 2 MFA enrollment tablist
    vi.spyOn(authApi, 'fetchSessionInfo').mockResolvedValue({
      authenticated: false,
      mfa_pending: false,
    });
    vi.spyOn(authApi, 'submitSetupClaim').mockResolvedValue({
      status: 'enrollment_required',
      enrollment_id: 'enr-1',
    });
    vi.spyOn(authApi, 'enrollTotp').mockResolvedValue({
      secret_base32: 'JBSWY3DPEHPK3PXP',
      otpauth_uri: 'otpauth://totp/kanban:admin?secret=JBSWY3DPEHPK3PXP',
    });

    const origLocation = window.location;
    Object.defineProperty(window, 'location', {
      writable: true,
      value: {
        href: 'https://kanban.local/setup?token=test-claim-token-123456',
        origin: 'https://kanban.local',
        pathname: '/setup',
        search: '?token=test-claim-token-123456',
        protocol: 'https:',
        assign: vi.fn(),
        replace: vi.fn(),
      },
    });

    const validSetupToken = `kb_setup_${'a'.repeat(43)}`;
    try {
      render(
        <MemoryRouter initialEntries={[`/setup?token=${validSetupToken}`]}>
          <SetupClaimPage initialToken={validSetupToken} />
        </MemoryRouter>,
      );

      fireEvent.change(screen.getByLabelText(/Server Administrator Username/i), {
        target: { value: 'rootadmin' },
      });
      fireEvent.change(screen.getByLabelText(/Display Name/i), {
        target: { value: 'Root Admin' },
      });
      fireEvent.change(screen.getByLabelText(/^Master Password/i), {
        target: { value: 'CorrectHorseBatteryStaple99!' },
      });
      fireEvent.change(screen.getByLabelText(/Confirm Password/i), {
        target: { value: 'CorrectHorseBatteryStaple99!' },
      });
      fireEvent.click(screen.getByRole('button', { name: /Claim Instance & Continue/i }));

      const passkeyTab = await screen.findByRole('tab', { name: /Passkey/i });
      const totpTab = screen.getByRole('tab', { name: /Authenticator App/i });
      expect(passkeyTab.id).toBe('setup-mfa-tab-webauthn');
      expect(passkeyTab.getAttribute('aria-controls')).toBe('setup-mfa-tabpanel');
      expect(totpTab.getAttribute('tabindex')).toBe('-1');

      const setupPanel = screen.getByRole('tabpanel');
      expect(setupPanel.id).toBe('setup-mfa-tabpanel');
      expect(setupPanel.getAttribute('aria-labelledby')).toBe('setup-mfa-tab-webauthn');

      passkeyTab.focus();
      fireEvent.keyDown(passkeyTab.parentElement ?? passkeyTab, { key: 'ArrowRight' });

      await waitFor(() => {
        expect(totpTab.getAttribute('aria-selected')).toBe('true');
        expect(screen.getByRole('tabpanel').getAttribute('aria-labelledby')).toBe(
          'setup-mfa-tab-totp',
        );
      });
    } finally {
      Object.defineProperty(window, 'location', {
        writable: true,
        value: origLocation,
      });
    }
  });

  it('enforces >= 24x24px fine and >= 44x44px coarse target sizes across all 5 auth and shell button classes', () => {
    const authCss = fs.readFileSync(path.join(SRC_ROOT, 'features/auth/auth.css'), 'utf8');
    expect(authCss).toMatch(/\.auth-toggle-visibility-btn\s*\{[^}]*min-width:\s*24px;/);
    expect(authCss).toMatch(/\.auth-toggle-visibility-btn\s*\{[^}]*min-height:\s*24px;/);
    expect(authCss).toMatch(/\.auth-copy-btn\s*\{[^}]*min-width:\s*24px;/);
    expect(authCss).toMatch(/\.auth-copy-btn\s*\{[^}]*min-height:\s*24px;/);
    expect(authCss).toMatch(/@media\s*[^{]*pointer:\s*coarse[^{]*\{[\s\S]*?\.auth-copy-btn[\s\S]*?\.auth-toggle-visibility-btn[\s\S]*?min-width:\s*var\(--tap-min,\s*44px\);[\s\S]*?min-height:\s*var\(--tap-min,\s*44px\);/);

    const layoutSwitcherCss = fs.readFileSync(
      path.join(SRC_ROOT, 'app/LayoutSwitcher.css'),
      'utf8',
    );
    expect(layoutSwitcherCss).toMatch(
      /\.kb-layout-switcher-mobile-btn\s*\{[^}]*min-width:\s*24px;/,
    );
    expect(layoutSwitcherCss).toMatch(
      /\.kb-layout-switcher-mobile-btn\s*\{[^}]*min-height:\s*24px;/,
    );
    expect(layoutSwitcherCss).toMatch(
      /@media\s*[^{]*pointer:\s*coarse[^{]*\{[\s\S]*?\.kb-layout-switcher-mobile-btn\s*\{[^}]*min-width:\s*var\(--tap-min,\s*44px\);[^}]*min-height:\s*var\(--tap-min,\s*44px\);/,
    );

    const breadcrumbCss = fs.readFileSync(path.join(SRC_ROOT, 'app/Breadcrumb.css'), 'utf8');
    expect(breadcrumbCss).toMatch(/\.kb-breadcrumb-back-btn\s*\{[^}]*min-width:\s*24px;/);
    expect(breadcrumbCss).toMatch(/\.kb-breadcrumb-back-btn\s*\{[^}]*min-height:\s*24px;/);
    expect(breadcrumbCss).toMatch(
      /@media\s*[^{]*pointer:\s*coarse[^{]*\{[\s\S]*?\.kb-breadcrumb-back-btn\s*\{[^}]*min-width:\s*var\(--tap-min,\s*44px\);[^}]*min-height:\s*var\(--tap-min,\s*44px\);/,
    );

    const sidebarCss = fs.readFileSync(path.join(SRC_ROOT, 'app/Sidebar.css'), 'utf8');
    expect(sidebarCss).toMatch(/\.kb-sidebar-add-project-btn\s*\{[^}]*min-width:\s*24px;/);
    expect(sidebarCss).toMatch(/\.kb-sidebar-add-project-btn\s*\{[^}]*min-height:\s*24px;/);
    expect(sidebarCss).toMatch(
      /@media\s*[^{]*pointer:\s*coarse[^{]*\{[\s\S]*?\.kb-sidebar-add-project-btn\s*\{[^}]*min-width:\s*var\(--tap-min,\s*44px\);[^}]*min-height:\s*var\(--tap-min,\s*44px\);/,
    );

    // Prevent global .auth-panel { margin: auto } (adminAuth.css) from causing /login CLS vertical jump
    expect(authCss).toMatch(/\.auth-container\s*\{[^}]*align-items:\s*flex-start;/);
    expect(authCss).toMatch(/\.auth-container\s*>\s*\.auth-panel\s*\{[^}]*margin:\s*0;/);
  });
});
