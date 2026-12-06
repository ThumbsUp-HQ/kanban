// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import React from 'react';
import fs from 'node:fs';
import path from 'node:path';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor, act } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { PasskeyEnrollModal } from '../PasskeyEnrollModal';
import * as personalSettingsApi from '../personalSettingsApi';
import { ApiProblem } from '../../../api/problem';

function renderModal(
  props: Partial<React.ComponentProps<typeof PasskeyEnrollModal>> = {},
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } }),
) {
  const defaultProps: React.ComponentProps<typeof PasskeyEnrollModal> = {
    isOpen: true,
    onClose: vi.fn(),
    onSuccess: vi.fn(),
    initialAttachment: 'platform',
    ...props,
  };

  return {
    ...render(
      <QueryClientProvider client={client}>
        <PasskeyEnrollModal {...defaultProps} />
      </QueryClientProvider>,
    ),
    client,
    props: defaultProps,
  };
}

describe('PasskeyEnrollModal (KAN-25)', () => {
  const mockOptions: personalSettingsApi.PublicKeyCredentialCreationOptionsJSON = {
    rp: { name: 'Kanban RP' },
    user: { id: 'dXNlcjE', name: 'alice', displayName: 'Alice' },
    challenge: 'Y2hhbGxlbmdlMQ',
    pubKeyCredParams: [{ alg: -7, type: 'public-key' }],
    timeout: 60000,
  };

  const mockCred = {
    id: 'cred-mock-id',
    rawId: new Uint8Array([1, 2, 3]).buffer,
    type: 'public-key',
    response: {
      clientDataJSON: new TextEncoder().encode('{"type":"webauthn.create"}').buffer,
      attestationObject: new Uint8Array([4, 5, 6]).buffer,
      getTransports: () => ['internal', 'hybrid'],
    },
    getClientExtensionResults: () => ({}),
  } as unknown as PublicKeyCredential;

  let mockCredentials: {
    create: ReturnType<typeof vi.fn>;
    get: ReturnType<typeof vi.fn>;
  };

  beforeEach(() => {
    vi.restoreAllMocks();

    mockCredentials = {
      create: vi.fn().mockResolvedValue(mockCred),
      get: vi.fn().mockResolvedValue(null),
    };

    Object.defineProperty(navigator, 'credentials', {
      writable: true,
      configurable: true,
      value: mockCredentials,
    });
  });

  it('renders nothing when isOpen is false', () => {
    const { container } = renderModal({ isOpen: false });
    expect(container.firstChild).toBeNull();
  });

  it('renders modal with initial attachment and switches radio choices', () => {
    renderModal({ initialAttachment: 'cross-platform' });

    expect(screen.getByRole('dialog')).toBeDefined();
    expect(screen.getByTestId('passkey-enroll-title')).toBeDefined();

    const crossRadio = screen.getByTestId<HTMLInputElement>('attachment-cross-platform-radio');
    expect(crossRadio.checked).toBe(true);

    const platformRadio = screen.getByTestId<HTMLInputElement>('attachment-platform-radio');
    fireEvent.click(platformRadio);
    expect(platformRadio.checked).toBe(true);

    const anyRadio = screen.getByTestId<HTMLInputElement>('attachment-any-radio');
    fireEvent.click(anyRadio);
    expect(anyRadio.checked).toBe(true);

    fireEvent.click(crossRadio);
    expect(crossRadio.checked).toBe(true);
  });

  it('calls onClose when clicking Cancel button or header close', () => {
    const onClose = vi.fn();
    renderModal({ onClose });

    const closeBtn = screen.getByTestId('passkey-enroll-close-btn');
    expect(closeBtn.getAttribute('aria-label')).toBe('Close');
    expect(closeBtn.textContent).toBe('✕');

    fireEvent.click(closeBtn);
    expect(onClose).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByTestId('passkey-enroll-cancel-btn'));
    expect(onClose).toHaveBeenCalledTimes(2);
  });

  it('dismisses modal on Escape key press when not submitting', () => {
    const onClose = vi.fn();
    renderModal({ onClose });

    fireEvent.keyDown(document, { key: 'Escape' });
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it('does not dismiss modal on Escape when mid-submitting', async () => {
    let resolveRegistration: ((val: unknown) => void) | undefined;
    const pendingPromise = new Promise((resolve) => {
      resolveRegistration = resolve;
    });
    vi.spyOn(personalSettingsApi, 'fetchWebauthnRegistrationOptions').mockReturnValueOnce(
      pendingPromise as never,
    );

    const onClose = vi.fn();
    renderModal({ onClose });

    fireEvent.change(screen.getByTestId('passkey-enroll-nickname-input'), {
      target: { value: 'Submitting Key' },
    });
    fireEvent.click(screen.getByTestId('passkey-enroll-submit-btn'));

    // While submitting, press Escape
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(onClose).not.toHaveBeenCalled();

    // Keydown other keys (e.g. Enter) should not trigger close
    fireEvent.keyDown(document, { key: 'Enter' });
    expect(onClose).not.toHaveBeenCalled();

    // Clean up pending promise and wait for submission to finish
    resolveRegistration?.({ ...mockOptions });
    await waitFor(() => {
      expect(screen.queryByTestId('passkey-enroll-submit-btn')).not.toBeNull();
    });
  });

  it('traps focus inside the modal on Tab and Shift+Tab', () => {
    renderModal();

    const input = screen.getByTestId('passkey-enroll-nickname-input');
    fireEvent.change(input, { target: { value: 'My Key' } });

    const closeBtn = screen.getByTestId('passkey-enroll-close-btn');
    const cancelBtn = screen.getByTestId('passkey-enroll-cancel-btn');

    // Focus last element (Cancel button) and press Tab -> cycles to first element (closeBtn)
    cancelBtn.focus();
    expect(document.activeElement).toBe(cancelBtn);

    fireEvent.keyDown(document, { key: 'Tab', shiftKey: false });
    expect(document.activeElement).toBe(closeBtn);

    // Focus first element (close button) and press Shift+Tab -> cycles to last element (Cancel)
    closeBtn.focus();
    expect(document.activeElement).toBe(closeBtn);

    fireEvent.keyDown(document, { key: 'Tab', shiftKey: true });
    expect(document.activeElement).toBe(cancelBtn);

    // If activeElement is outside modal, Tab focuses first element
    document.body.focus();
    fireEvent.keyDown(document, { key: 'Tab', shiftKey: false });
    expect(document.activeElement).toBe(closeBtn);

    // If activeElement is outside modal, Shift+Tab focuses last element
    document.body.focus();
    fireEvent.keyDown(document, { key: 'Tab', shiftKey: true });
    expect(document.activeElement).toBe(cancelBtn);
  });

  it('updates attachment choice when initialAttachment prop changes', () => {
    const { rerender } = renderModal({ initialAttachment: 'platform' });
    expect(screen.getByTestId<HTMLInputElement>('attachment-platform-radio').checked).toBe(true);

    rerender(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <PasskeyEnrollModal
          isOpen={true}
          onClose={vi.fn()}
          onSuccess={vi.fn()}
          initialAttachment="cross-platform"
        />
      </QueryClientProvider>,
    );
    expect(screen.getByTestId<HTMLInputElement>('attachment-cross-platform-radio').checked).toBe(true);
  });

  it('prevents default on Tab when modal has no focusable elements', () => {
    renderModal();
    const modal = screen.getByTestId('passkey-enroll-modal');
    const focusables = modal.querySelectorAll('button, input');
    focusables.forEach((el) => {
      el.setAttribute('disabled', 'true');
    });

    const tabEvent = new KeyboardEvent('keydown', { key: 'Tab', bubbles: true, cancelable: true });
    const spy = vi.spyOn(tabEvent, 'preventDefault');
    document.dispatchEvent(tabEvent);
    expect(spy).toHaveBeenCalled();
  });

  it('allows normal Tab and Shift+Tab navigation for elements in the middle', () => {
    renderModal();
    const input = screen.getByTestId('passkey-enroll-nickname-input');
    input.focus();
    expect(document.activeElement).toBe(input);

    const tabEvent = new KeyboardEvent('keydown', { key: 'Tab', shiftKey: false, bubbles: true, cancelable: true });
    const tabSpy = vi.spyOn(tabEvent, 'preventDefault');
    document.dispatchEvent(tabEvent);
    expect(tabSpy).not.toHaveBeenCalled();

    const shiftTabEvent = new KeyboardEvent('keydown', { key: 'Tab', shiftKey: true, bubbles: true, cancelable: true });
    const shiftTabSpy = vi.spyOn(shiftTabEvent, 'preventDefault');
    document.dispatchEvent(shiftTabEvent);
    expect(shiftTabSpy).not.toHaveBeenCalled();
  });

  it('prevents submission when nickname is empty or whitespace', () => {
    renderModal();

    const input = screen.getByTestId('passkey-enroll-nickname-input');
    const form = input.closest('form');
    expect(form).not.toBeNull();
    if (form) {
      fireEvent.submit(form);
    }

    expect(screen.getByTestId('passkey-enroll-error')).toBeDefined();
    expect(screen.getByTestId('passkey-enroll-error').textContent).toContain('Nickname is required.');
  });

  it('prevents submission when nickname exceeds 64 characters', () => {
    renderModal();

    const input = screen.getByTestId<HTMLInputElement>('passkey-enroll-nickname-input');
    fireEvent.change(input, { target: { value: 'a'.repeat(65) } });

    const form = input.closest('form');
    expect(form).not.toBeNull();
    if (form) {
      fireEvent.submit(form);
    }

    expect(screen.getByTestId('passkey-enroll-error')).toBeDefined();
    expect(screen.getByTestId('passkey-enroll-error').textContent).toContain('Nickname must not exceed 64 characters.');
  });

  it('completes passkey registration flow successfully', async () => {
    const getOptionsSpy = vi
      .spyOn(personalSettingsApi, 'fetchWebauthnRegistrationOptions')
      .mockResolvedValueOnce(mockOptions);
    const verifySpy = vi
      .spyOn(personalSettingsApi, 'verifyWebauthnRegistration')
      .mockResolvedValueOnce({ verified: true, credential_id: 'cred-123', nickname: 'MacBook Touch ID' });

    const onSuccess = vi.fn();
    const onClose = vi.fn();
    const { client } = renderModal({ onSuccess, onClose, initialAttachment: 'platform' });

    const invalidateSpy = vi.spyOn(client, 'invalidateQueries');

    const input = screen.getByTestId('passkey-enroll-nickname-input');
    fireEvent.change(input, { target: { value: 'MacBook Touch ID' } });

    const submitBtn = screen.getByTestId('passkey-enroll-submit-btn');
    fireEvent.click(submitBtn);

    await waitFor(() => {
      expect(getOptionsSpy).toHaveBeenCalledWith('platform');
      expect(mockCredentials.create).toHaveBeenCalled();
      expect(verifySpy).toHaveBeenCalledWith(
        expect.objectContaining({
          nickname: 'MacBook Touch ID',
        }),
      );
      const verifyCall = verifySpy.mock.calls[0]?.[0];
      expect(verifyCall?.credential.id).toBe('cred-mock-id');
      expect(onSuccess).toHaveBeenCalledWith('Passkey registered successfully.');
      expect(onClose).toHaveBeenCalled();
      expect(window.localStorage.getItem('kb_passkey_preferred')).toBe('1');
      expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ['myPasskeys'] });
      expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ['myMfaStatus'] });
    });
  });

  it('handles any authenticator choice passing undefined to registration options', async () => {
    const getOptionsSpy = vi
      .spyOn(personalSettingsApi, 'fetchWebauthnRegistrationOptions')
      .mockResolvedValueOnce(mockOptions);
    vi.spyOn(personalSettingsApi, 'verifyWebauthnRegistration').mockResolvedValueOnce({
      verified: true,
      credential_id: 'cred-any',
      nickname: 'Any Key',
    });

    renderModal({ initialAttachment: 'platform' });

    fireEvent.click(screen.getByTestId('attachment-any-radio'));
    fireEvent.change(screen.getByTestId('passkey-enroll-nickname-input'), {
      target: { value: 'Any Key' },
    });
    fireEvent.click(screen.getByTestId('passkey-enroll-submit-btn'));

    await waitFor(() => {
      expect(getOptionsSpy).toHaveBeenCalledWith(undefined);
    });
  });

  it('handles null credential from navigator.credentials.create', async () => {
    vi.spyOn(personalSettingsApi, 'fetchWebauthnRegistrationOptions').mockResolvedValueOnce(mockOptions);
    mockCredentials.create.mockResolvedValueOnce(null);

    renderModal();

    fireEvent.change(screen.getByTestId('passkey-enroll-nickname-input'), {
      target: { value: 'Null Key' },
    });
    fireEvent.click(screen.getByTestId('passkey-enroll-submit-btn'));

    await waitFor(() => {
      expect(screen.getByTestId('passkey-enroll-error').textContent).toContain('Credential creation returned null.');
    });
  });

  it('handles NotAllowedError user cancellation or timeout', async () => {
    vi.spyOn(personalSettingsApi, 'fetchWebauthnRegistrationOptions').mockResolvedValueOnce(mockOptions);
    const notAllowed = new Error('The operation was cancelled by the user.');
    notAllowed.name = 'NotAllowedError';
    mockCredentials.create.mockRejectedValueOnce(notAllowed);

    renderModal();

    fireEvent.change(screen.getByTestId('passkey-enroll-nickname-input'), {
      target: { value: 'Cancelled Key' },
    });
    fireEvent.click(screen.getByTestId('passkey-enroll-submit-btn'));

    await waitFor(() => {
      expect(screen.getByTestId('passkey-enroll-error').textContent).toContain(
        'Passkey registration was cancelled or timed out. Please try again.',
      );
    });
  });

  it('handles ApiProblem during registration options or verify', async () => {
    const problem = new ApiProblem(409, { code: 'CREDENTIAL_LIMIT', detail: 'Maximum of 10 credentials reached.' });
    vi.spyOn(personalSettingsApi, 'fetchWebauthnRegistrationOptions').mockRejectedValueOnce(problem);

    renderModal();

    const input = screen.getByTestId('passkey-enroll-nickname-input');
    fireEvent.change(input, {
      target: { value: 'YubiKey 5C' },
    });
    fireEvent.click(screen.getByTestId('passkey-enroll-submit-btn'));

    await waitFor(() => {
      expect(screen.getByTestId('passkey-enroll-error').textContent).toContain('Maximum of 10 credentials reached.');
    });

    // Typing in nickname input clears errorMsg
    fireEvent.change(input, {
      target: { value: 'YubiKey 5C New' },
    });
    expect(screen.queryByTestId('passkey-enroll-error')).toBeNull();
  });

  it('handles ApiProblem with title fallback and generic fallback', async () => {
    const problemWithTitle = new ApiProblem(400, { title: 'Registration Rejected' });
    vi.spyOn(personalSettingsApi, 'fetchWebauthnRegistrationOptions').mockRejectedValueOnce(problemWithTitle);

    renderModal();

    const input = screen.getByTestId('passkey-enroll-nickname-input');
    fireEvent.change(input, { target: { value: 'Title Only Key' } });
    fireEvent.click(screen.getByTestId('passkey-enroll-submit-btn'));

    await waitFor(() => {
      expect(screen.getByTestId('passkey-enroll-error').textContent).toContain('Registration Rejected');
    });

    // ApiProblem without detail and without title
    const problemEmpty = new ApiProblem(500, {});
    vi.spyOn(personalSettingsApi, 'fetchWebauthnRegistrationOptions').mockRejectedValueOnce(problemEmpty);

    fireEvent.click(screen.getByTestId('passkey-enroll-submit-btn'));
    await waitFor(() => {
      expect(screen.getByTestId('passkey-enroll-error').textContent).toContain('Failed to register passkey.');
    });
  });

  it('handles non-Error thrown during registration', async () => {
    vi.spyOn(personalSettingsApi, 'fetchWebauthnRegistrationOptions').mockRejectedValueOnce('Network failure');

    renderModal();

    fireEvent.change(screen.getByTestId('passkey-enroll-nickname-input'), {
      target: { value: 'Test String Throw' },
    });
    fireEvent.click(screen.getByTestId('passkey-enroll-submit-btn'));

    await waitFor(() => {
      expect(screen.getByTestId('passkey-enroll-error').textContent).toContain(
        'An unexpected error occurred during passkey registration.',
      );
    });
  });

  it('handles generic Error during registration with empty message fallback', async () => {
    vi.spyOn(personalSettingsApi, 'fetchWebauthnRegistrationOptions').mockRejectedValueOnce(new Error(''));

    renderModal();

    fireEvent.change(screen.getByTestId('passkey-enroll-nickname-input'), {
      target: { value: 'Empty Msg Key' },
    });
    fireEvent.click(screen.getByTestId('passkey-enroll-submit-btn'));

    await waitFor(() => {
      expect(screen.getByTestId('passkey-enroll-error').textContent).toContain('Failed to register passkey.');
    });
  });

  it('delegates to onInterceptAal2 when AAL2 stepup is challenged', async () => {
    const aal2Problem = new ApiProblem(403, { code: 'AAL2_REQUIRED', challenge_id: 'stepup-123', methods: ['webauthn', 'totp'] });
    vi.spyOn(personalSettingsApi, 'fetchWebauthnRegistrationOptions').mockRejectedValueOnce(aal2Problem);

    const onInterceptAal2 = vi.fn().mockReturnValue(true);
    renderModal({ onInterceptAal2 });

    fireEvent.change(screen.getByTestId('passkey-enroll-nickname-input'), {
      target: { value: 'AAL2 Key' },
    });
    fireEvent.click(screen.getByTestId('passkey-enroll-submit-btn'));

    await waitFor(() => {
      expect(onInterceptAal2).toHaveBeenCalledWith(aal2Problem, expect.any(Function));
    });
  });

  describe('KAN-498: FieldHelpHint in PasskeyEnrollModal', () => {
    it('renders FieldHelpHint triggers on Nickname and Authenticator Type with ARIA and testId', () => {
      renderModal();

      const nicknameHelp = screen.getByTestId('passkey-nickname-help');
      const attachmentHelp = screen.getByTestId('passkey-attachment-help');

      expect(nicknameHelp).toBeDefined();
      expect(attachmentHelp).toBeDefined();

      expect(nicknameHelp.getAttribute('aria-haspopup')).toBeNull();
      expect(nicknameHelp.getAttribute('tabindex')).toBe('-1');
      expect(nicknameHelp.getAttribute('aria-expanded')).toBe('false');
      expect(nicknameHelp.getAttribute('aria-label')).toContain('Passkey Nickname');

      expect(attachmentHelp.getAttribute('aria-haspopup')).toBeNull();
      expect(attachmentHelp.getAttribute('tabindex')).toBe('-1');
      expect(attachmentHelp.getAttribute('aria-expanded')).toBe('false');
      expect(attachmentHelp.getAttribute('aria-label')).toContain('Authenticator Attachment');

      // Zero inline style props (strict CSP requirement)
      expect(nicknameHelp.style.length).toBe(0);
      expect(attachmentHelp.style.length).toBe(0);

      // Ensure FieldHelpHint triggers are siblings and not nested inside label elements (HTML A11y invariant)
      const nicknameLabel = screen.getByText('Nickname');
      expect(nicknameLabel.tagName.toLowerCase()).toBe('label');
      expect(nicknameLabel.contains(nicknameHelp)).toBe(false);

      const attachmentLabel = screen.getByText('Authenticator Type');
      expect(attachmentLabel.contains(attachmentHelp)).toBe(false);
    });

    it('opens nickname help popover on focus and displays summary, example, and doc link', () => {
      renderModal();

      const nicknameHelp = screen.getByTestId('passkey-nickname-help');
      act(() => {
        fireEvent.click(nicknameHelp);
      });

      const popover = screen.getByTestId('passkey-nickname-help-popover');
      expect(popover).toBeDefined();
      expect(popover.getAttribute('role')).toBe('region');
      expect(popover.textContent).toContain('Passkey Nickname');
      expect(popover.textContent).toContain('friendly label');
      expect(popover.textContent).toContain('MacBook Touch ID');

      const docLink = popover.querySelector<HTMLAnchorElement>('.field-help-hint-link');
      expect(docLink).not.toBeNull();
      expect(docLink?.getAttribute('href')).toBe('/docs/multi-card-authentication-studio#webauthn-passkeys-and-totp-enrollment');

      act(() => {
        fireEvent.keyDown(nicknameHelp, { key: 'Escape' });
      });
      expect(screen.queryByTestId('passkey-nickname-help-popover')).toBeNull();
    });

    it('opens attachment help popover on focus and displays platform vs cross-platform explanation', () => {
      renderModal();

      const attachmentHelp = screen.getByTestId('passkey-attachment-help');
      act(() => {
        fireEvent.click(attachmentHelp);
      });

      const popover = screen.getByTestId('passkey-attachment-help-popover');
      expect(popover).toBeDefined();
      expect(popover.getAttribute('role')).toBe('region');
      expect(popover.textContent).toContain('Authenticator Attachment');
      expect(popover.textContent).toContain('Passkey (Platform)');
      expect(popover.textContent).toContain('Touch ID, Face ID, Windows Hello');
      expect(popover.textContent).toContain('Hardware Key (Cross-Platform)');
      expect(popover.textContent).toContain('YubiKey or Feitian');

      const docLink = popover.querySelector<HTMLAnchorElement>('.field-help-hint-link');
      expect(docLink).not.toBeNull();
      expect(docLink?.getAttribute('href')).toBe('/docs/multi-card-authentication-studio#webauthn-passkeys-and-totp-enrollment');

      act(() => {
        fireEvent.keyDown(attachmentHelp, { key: 'Escape' });
      });
      expect(screen.queryByTestId('passkey-attachment-help-popover')).toBeNull();
    });

    it('isolates Escape key: closes open FieldHelpHint without closing PasskeyEnrollModal', () => {
      const onClose = vi.fn();
      renderModal({ onClose });

      const nicknameHelp = screen.getByTestId('passkey-nickname-help');
      act(() => {
        fireEvent.click(nicknameHelp);
      });

      expect(screen.getByTestId('passkey-nickname-help-popover')).toBeDefined();

      // Fire Escape while popover is open
      act(() => {
        fireEvent.keyDown(nicknameHelp, { key: 'Escape' });
      });

      // Popover closes
      expect(screen.queryByTestId('passkey-nickname-help-popover')).toBeNull();

      // Modal onClose must NOT have been called
      expect(onClose).not.toHaveBeenCalled();

      // Document keydown Escape while a hint is actively open in controller
      act(() => {
        fireEvent.click(nicknameHelp);
      });
      expect(screen.getByTestId('passkey-nickname-help-popover')).toBeDefined();
      const escEvent = new KeyboardEvent('keydown', { key: 'Escape', bubbles: true });
      act(() => {
        document.dispatchEvent(escEvent);
      });
      expect(onClose).not.toHaveBeenCalled();

      // Click to open, focus inside popover, press Escape, popover closes
      act(() => {
        fireEvent.click(nicknameHelp);
      });
      const popover = screen.getByTestId('passkey-nickname-help-popover');
      act(() => {
        fireEvent.keyDown(popover, { key: 'Escape' });
      });
      expect(screen.queryByTestId('passkey-nickname-help-popover')).toBeNull();

      // When popover is closed, Escape closes the modal
      act(() => {
        fireEvent.keyDown(document, { key: 'Escape' });
      });
      expect(onClose).toHaveBeenCalledTimes(1);
    });

    it('renders cleanly in Light and Dark themes with zero inline style violations', () => {
      // Test Light theme
      document.documentElement.setAttribute('data-theme', 'light');
      const { unmount } = renderModal();

      const nicknameHelpLight = screen.getByTestId('passkey-nickname-help');
      expect(nicknameHelpLight.style.length).toBe(0);

      act(() => {
        fireEvent.click(nicknameHelpLight);
      });
      const popoverLight = screen.getByTestId('passkey-nickname-help-popover');
      expect(popoverLight).toBeDefined();
      expect(popoverLight.style.color).toBe('');
      expect(popoverLight.style.backgroundColor).toBe('');

      act(() => {
        fireEvent.keyDown(nicknameHelpLight, { key: 'Escape' });
      });
      unmount();

      // Test Dark theme
      document.documentElement.setAttribute('data-theme', 'dark');
      renderModal();

      const nicknameHelpDark = screen.getByTestId('passkey-nickname-help');
      expect(nicknameHelpDark.style.length).toBe(0);

      act(() => {
        fireEvent.click(nicknameHelpDark);
      });
      const popoverDark = screen.getByTestId('passkey-nickname-help-popover');
      expect(popoverDark).toBeDefined();
      expect(popoverDark.style.color).toBe('');
      expect(popoverDark.style.backgroundColor).toBe('');

      act(() => {
        fireEvent.keyDown(nicknameHelpDark, { key: 'Escape' });
      });

      document.documentElement.removeAttribute('data-theme');
    });

    it('verifies CSS layout rules for adjacent (?) placement, 6px gap, and mobile responsive visibility', () => {
      const cssPath = path.resolve(import.meta.dirname, '../PasskeyEnrollModal.css');
      const cssContent = fs.readFileSync(cssPath, 'utf8');

      // Theme modes support
      expect(cssContent).toContain(':root {');
      expect(cssContent).toContain("[data-theme='dark']");
      expect(cssContent).toContain("@media (prefers-color-scheme: dark)");

      // Adjacent (?) placement and 6px gap
      expect(cssContent).toContain('.kb-passkey-enroll-label-row');
      expect(cssContent).toContain('gap: 6px;');
      expect(cssContent).toContain('.kb-passkey-enroll-label-row .field-help-hint');
      expect(cssContent).toContain('margin: 0;');

      // Mobile responsive visibility
      expect(cssContent).toContain('@media (max-width: 480px)');
      expect(cssContent).toContain('calc(100dvh');
    });
  });
});
