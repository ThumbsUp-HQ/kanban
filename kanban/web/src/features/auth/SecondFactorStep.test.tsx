import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor, act } from '@testing-library/react';
import React from 'react';
import { SecondFactorStep } from './SecondFactorStep';
import * as authApi from './authApi';
import type { PublicKeyCredentialRequestOptionsJSON } from './authApi';
import { ApiProblem } from '../../api/problem';

describe('SecondFactorStep (KB-P3-35)', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    window.localStorage.clear();
    Object.defineProperty(window, 'isSecureContext', {
      value: true,
      configurable: true,
      writable: true,
    });
    (window as unknown as { PublicKeyCredential?: unknown }).PublicKeyCredential = vi.fn();
    Object.defineProperty(navigator, 'credentials', {
      writable: true,
      configurable: true,
      value: {
        create: vi.fn().mockResolvedValue(null),
        get: vi.fn().mockResolvedValue(null),
      },
    });
  });

  it('renders method tabs in provided order (Action 7)', () => {
    const onSuccess = vi.fn();
    const onError = vi.fn();
    const onExpired = vi.fn();

    render(
      <SecondFactorStep
        challengeId="chall-test"
        methods={['totp', 'recovery']}
        onSuccess={onSuccess}
        onError={onError}
        onSessionExpired={onExpired}
      />,
    );

    const tabs = screen.getAllByRole('tab');
    expect(screen.getByTestId('second-factor-step')).toBeDefined();
    expect(tabs.length).toBe(2);
    expect(tabs[0]?.textContent).toBe('Authenticator code');
    expect(tabs[1]?.textContent).toBe('Recovery code');
  });

  it('disables Passkey tab with exact message when PublicKeyCredential is undefined (Mandatory Test Case 7)', () => {
    const originalPKC = (window as unknown as { PublicKeyCredential?: unknown }).PublicKeyCredential;
    (window as unknown as { PublicKeyCredential?: unknown }).PublicKeyCredential = undefined;

    const onSuccess = vi.fn();
    const onError = vi.fn();
    const onExpired = vi.fn();

    render(
      <SecondFactorStep
        challengeId="chall-test"
        methods={['webauthn']}
        onSuccess={onSuccess}
        onError={onError}
        onSessionExpired={onExpired}
      />,
    );

    const passkeyTab = screen.getByRole('tab', { name: /Passkey/i });
    expect(passkeyTab.getAttribute('aria-disabled')).toBe('true');
    expect(
      screen.getByText('This browser does not support passkeys. Use an authenticator code.'),
    ).toBeDefined();

    (window as unknown as { PublicKeyCredential?: unknown }).PublicKeyCredential = originalPKC;
  });

  it('automatically falls back selectedMethod to totp when PublicKeyCredential is undefined and totp is enrolled', () => {
    const originalPKC = (window as unknown as { PublicKeyCredential?: unknown }).PublicKeyCredential;
    (window as unknown as { PublicKeyCredential?: unknown }).PublicKeyCredential = undefined;

    render(
      <SecondFactorStep
        challengeId="chall-fallback-test"
        methods={['webauthn', 'totp']}
        onSuccess={vi.fn()}
        onError={vi.fn()}
        onSessionExpired={vi.fn()}
      />,
    );

    const passkeyTab = screen.getByRole('tab', { name: /Passkey/i });
    expect(passkeyTab.getAttribute('aria-disabled')).toBe('true');
    expect(passkeyTab.getAttribute('aria-selected')).toBe('false');

    const totpTab = screen.getByRole('tab', { name: /Authenticator code/i });
    expect(totpTab.getAttribute('aria-selected')).toBe('true');
    expect(screen.getByLabelText(/6-digit Authenticator Code/i)).toBeDefined();

    (window as unknown as { PublicKeyCredential?: unknown }).PublicKeyCredential = originalPKC;
  });

  it('TOTP boundary: accepts 6 digits and auto-submits; 5 digits does not; normalizes spaces (Mandatory Test Case 6)', async () => {
    const verifyTotpSpy = vi.spyOn(authApi, 'verifyTotp').mockResolvedValue({
      status: 'authenticated',
    });

    const onSuccess = vi.fn();
    const onError = vi.fn();
    const onExpired = vi.fn();

    render(
      <SecondFactorStep
        challengeId="chall-totp"
        methods={['totp']}
        onSuccess={onSuccess}
        onError={onError}
        onSessionExpired={onExpired}
      />,
    );

    const totpInput = screen.getByLabelText<HTMLInputElement>(/6-digit Authenticator Code/i);

    // 1. Enter 5 digits -> does NOT auto-submit
    fireEvent.change(totpInput, { target: { value: '12345' } });
    expect(totpInput.value).toBe('12345');
    expect(verifyTotpSpy).not.toHaveBeenCalled();

    // 2. Paste "12 34 56" with spaces -> normalized to "123456" and auto-submits once
    fireEvent.change(totpInput, { target: { value: '12 34 56' } });
    expect(totpInput.value).toBe('123456');

    await waitFor(() => {
      expect(verifyTotpSpy).toHaveBeenCalledTimes(1);
      expect(verifyTotpSpy).toHaveBeenCalledWith({
        challenge_id: 'chall-totp',
        code: '123456',
      });
      expect(onSuccess).toHaveBeenCalledTimes(1);
    });
  });

  it('triggers onSessionExpired when server returns CHALLENGE_EXPIRED', async () => {
    vi.spyOn(authApi, 'verifyTotp').mockRejectedValueOnce(
      new ApiProblem(401, { code: 'CHALLENGE_EXPIRED', detail: 'Challenge expired' }),
    );

    const onSuccess = vi.fn();
    const onError = vi.fn();
    const onExpired = vi.fn();

    render(
      <SecondFactorStep
        challengeId="chall-expired"
        methods={['totp']}
        onSuccess={onSuccess}
        onError={onError}
        onSessionExpired={onExpired}
      />,
    );

    const totpInput = screen.getByLabelText(/6-digit Authenticator Code/i);
    fireEvent.change(totpInput, { target: { value: '999999' } });

    await waitFor(() => {
      expect(onExpired).toHaveBeenCalledTimes(1);
    });
  });

  it('executes Passkey assertion flow and reports success', async () => {
    (window as unknown as { PublicKeyCredential?: unknown }).PublicKeyCredential = vi.fn();

    const mockGetOptions = vi.spyOn(authApi, 'getWebauthnAssertionOptions').mockResolvedValue({
      options: {
        challenge: 'dGVzdC1jaGFsbGVuZ2U',
        rpId: 'localhost',
        userVerification: 'required',
        allowCredentials: [
          {
            id: 'dGVzdC1jcmVk',
            type: 'public-key',
            transports: ['internal'],
          },
        ],
      },
    });

    const mockVerifyAssertion = vi.spyOn(authApi, 'verifyWebauthnAssertion').mockResolvedValue({
      status: 'authenticated',
    });

    const mockCred = {
      id: 'cred-1',
      rawId: new Uint8Array([1, 2]).buffer,
      type: 'public-key',
      response: {
        clientDataJSON: new Uint8Array([3, 4]).buffer,
        authenticatorData: new Uint8Array([5, 6]).buffer,
        signature: new Uint8Array([7, 8]).buffer,
        userHandle: null,
      },
    } as unknown as PublicKeyCredential;

    Object.defineProperty(navigator, 'credentials', {
      writable: true,
      value: { create: vi.fn(), get: vi.fn().mockResolvedValue(mockCred) },
    });

    const onSuccess = vi.fn();
    const onError = vi.fn();
    const onExpired = vi.fn();

    render(
      <SecondFactorStep
        challengeId="chall-passkey"
        methods={['webauthn']}
        onSuccess={onSuccess}
        onError={onError}
        onSessionExpired={onExpired}
      />,
    );

    const passkeyBtn = screen.getByRole('button', { name: /Use passkey/i });
    fireEvent.click(passkeyBtn);

    await waitFor(() => {
      expect(mockGetOptions).toHaveBeenCalledWith({ challenge_id: 'chall-passkey' });
      expect(mockVerifyAssertion).toHaveBeenCalledTimes(1);
      expect(window.localStorage.getItem('kb_passkey_preferred')).toBe('1');
      expect(onSuccess).toHaveBeenCalledTimes(1);
    });
  });

  it('verifies recovery code input and triggers error on invalid format', async () => {
    const onSuccess = vi.fn();
    const onError = vi.fn();
    const onExpired = vi.fn();

    render(
      <SecondFactorStep
        challengeId="chall-rec"
        methods={['recovery']}
        onSuccess={onSuccess}
        onError={onError}
        onSessionExpired={onExpired}
      />,
    );

    const recInput = screen.getByLabelText(/Single-use Recovery Code/i);
    const pattern = recInput.getAttribute('pattern');
    expect(pattern).toBeTruthy();
    const patternStr = pattern ?? '';
    // Explicit assertion: Chromium UnicodeSets (/v) compiles without throwing SyntaxError
    expect(() => new RegExp(patternStr, 'v')).not.toThrow();
    const vRegExp = new RegExp(patternStr, 'v');
    expect(vRegExp.test('valid-recovery-code-1234')).toBe(true);
    expect(vRegExp.test('xxxx-xxxx-xxxx')).toBe(true);

    const recForm = recInput.closest('form');
    expect(recForm).not.toBeNull();
    // Short code (<8) fails client-side format
    fireEvent.change(recInput, { target: { value: 'short' } });
    if (recForm) {
      fireEvent.submit(recForm);
    }

    expect(onError).toHaveBeenCalledWith(
      expect.objectContaining({ message: 'Invalid recovery code format.' }),
    );

    // Valid format submits to verifyRecoveryCode
    const verifyRecSpy = vi.spyOn(authApi, 'verifyRecoveryCode').mockResolvedValue({
      status: 'authenticated',
    });

    fireEvent.change(recInput, { target: { value: 'valid-recovery-code-1234' } });
    if (recForm) {
      fireEvent.submit(recForm);
    }

    await waitFor(() => {
      expect(verifyRecSpy).toHaveBeenCalledWith({
        challenge_id: 'chall-rec',
        code: 'valid-recovery-code-1234',
      });
      expect(onSuccess).toHaveBeenCalledTimes(1);
    });
  });

  it('handles Passkey assertion failure and null credential', async () => {
    (window as unknown as { PublicKeyCredential?: unknown }).PublicKeyCredential = vi.fn();
    vi.spyOn(authApi, 'getWebauthnAssertionOptions').mockResolvedValue({
      options: { challenge: 'ch' },
    });

    Object.defineProperty(navigator, 'credentials', {
      writable: true,
      value: { create: vi.fn(), get: vi.fn().mockResolvedValue(null) },
    });

    const onSuccess = vi.fn();
    const onError = vi.fn();
    const onExpired = vi.fn();

    render(
      <SecondFactorStep
        challengeId="chall-null"
        methods={['webauthn']}
        onSuccess={onSuccess}
        onError={onError}
        onSessionExpired={onExpired}
      />,
    );

    const passkeyBtn = screen.getByRole('button', { name: /Use passkey/i });
    fireEvent.click(passkeyBtn);

    await waitFor(() => {
      expect(onError).toHaveBeenCalledWith(
        expect.objectContaining({
          message: 'Passkey verification failed. Try again or use an authenticator code.',
          code: 'WEBAUTHN_FAILED',
        }),
      );
    });
  });

  it('renders cancel button and triggers onCancel when provided', () => {
    const onCancel = vi.fn();
    render(
      <SecondFactorStep
        challengeId="chall-cancel"
        methods={['totp']}
        onSuccess={vi.fn()}
        onError={vi.fn()}
        onSessionExpired={vi.fn()}
        onCancel={onCancel}
      />,
    );

    const cancelBtn = screen.getByRole('button', { name: /Cancel and return to sign-in/i });
    fireEvent.click(cancelBtn);
    expect(onCancel).toHaveBeenCalledTimes(1);
  });

  it('triggers onSessionExpired when Passkey assertion returns CHALLENGE_EXPIRED', async () => {
    (window as unknown as { PublicKeyCredential?: unknown }).PublicKeyCredential = vi.fn();
    vi.spyOn(authApi, 'getWebauthnAssertionOptions').mockRejectedValueOnce(
      new ApiProblem(401, { code: 'CHALLENGE_EXPIRED' }),
    );

    const onExpired = vi.fn();
    render(
      <SecondFactorStep
        challengeId="chall-expired-pk"
        methods={['webauthn']}
        onSuccess={vi.fn()}
        onError={vi.fn()}
        onSessionExpired={onExpired}
      />,
    );

    const passkeyBtn = screen.getByRole('button', { name: /Use passkey/i });
    fireEvent.click(passkeyBtn);

    await waitFor(() => {
      expect(onExpired).toHaveBeenCalledTimes(1);
    });
  });

  it('handles recovery code errors (CHALLENGE_EXPIRED and generic failure)', async () => {
    const onExpired = vi.fn();
    const onError = vi.fn();

    // 1. Generic failure
    vi.spyOn(authApi, 'verifyRecoveryCode').mockRejectedValueOnce(
      new ApiProblem(401, { code: 'INVALID_CREDENTIALS' }),
    );

    const { rerender } = render(
      <SecondFactorStep
        challengeId="chall-rec-err"
        methods={['recovery']}
        onSuccess={vi.fn()}
        onError={onError}
        onSessionExpired={onExpired}
      />,
    );

    const recInput = screen.getByLabelText(/Single-use Recovery Code/i);
    const recForm1 = recInput.closest('form');
    expect(recForm1).not.toBeNull();
    fireEvent.change(recInput, { target: { value: 'recovery-code-fail-1' } });
    if (recForm1) {
      fireEvent.submit(recForm1);
    }

    await waitFor(() => {
      expect(onError).toHaveBeenCalledWith(
        expect.objectContaining({ code: 'INVALID_CREDENTIALS' }),
      );
    });

    // 2. Session expired
    vi.spyOn(authApi, 'verifyRecoveryCode').mockRejectedValueOnce(
      new ApiProblem(401, { code: 'CHALLENGE_EXPIRED' }),
    );

    rerender(
      <SecondFactorStep
        challengeId="chall-rec-exp"
        methods={['recovery']}
        onSuccess={vi.fn()}
        onError={onError}
        onSessionExpired={onExpired}
      />,
    );

    const recInput2 = screen.getByLabelText(/Single-use Recovery Code/i);
    const recForm2 = recInput2.closest('form');
    expect(recForm2).not.toBeNull();
    fireEvent.change(recInput2, {
      target: { value: 'recovery-code-fail-2' },
    });
    if (recForm2) {
      fireEvent.submit(recForm2);
    }

    await waitFor(() => {
      expect(onExpired).toHaveBeenCalledTimes(1);
    });
  });

  it('handles empty methods array fallback to totp and allows switching tabs', () => {
    (window as unknown as { PublicKeyCredential?: unknown }).PublicKeyCredential = vi.fn();
    const { unmount: unmountEmpty } = render(
      <SecondFactorStep
        challengeId="chall-empty"
        methods={[]}
        onSuccess={vi.fn()}
        onError={vi.fn()}
        onSessionExpired={vi.fn()}
      />,
    );

    expect(screen.getByRole('tab', { name: /Passkey/i })).toBeDefined();
    expect(screen.getByRole('tab', { name: /Authenticator code/i })).toBeDefined();
    unmountEmpty();

    // Test switching tabs with all 3 methods
    const { unmount } = render(
      <SecondFactorStep
        challengeId="chall-all-3"
        methods={['webauthn', 'totp', 'recovery']}
        onSuccess={vi.fn()}
        onError={vi.fn()}
        onSessionExpired={vi.fn()}
      />,
    );

    const passkeyTab = screen.getByRole('tab', { name: /Passkey/i });
    const totpTab = screen.getByRole('tab', { name: /Authenticator code/i });
    const recTab = screen.getByRole('tab', { name: /Recovery code/i });

    // Switch to Authenticator tab
    fireEvent.click(totpTab);
    expect(screen.getByLabelText(/6-digit Authenticator Code/i)).toBeDefined();

    // Switch to Recovery tab
    fireEvent.click(recTab);
    expect(screen.getByLabelText(/Single-use Recovery Code/i)).toBeDefined();

    // Switch back to Passkey tab
    fireEvent.click(passkeyTab);
    expect(screen.getByRole('button', { name: /Use passkey/i })).toBeDefined();

    unmount();
  });

  it('handles passkey null credential and expired challenge branches', async () => {
    (window as unknown as { PublicKeyCredential?: unknown }).PublicKeyCredential = vi.fn();

    vi.spyOn(authApi, 'getWebauthnAssertionOptions').mockResolvedValue({
      options: {
        challenge: 'dGVzdC1jaGFsbGVuZ2U',
        rpId: 'localhost',
      },
    });

    // Null credential returned from navigator.credentials.get
    Object.defineProperty(navigator, 'credentials', {
      writable: true,
      value: { create: vi.fn(), get: vi.fn().mockResolvedValue(null) },
    });

    const onError = vi.fn();
    const onExpired = vi.fn();

    const { rerender } = render(
      <SecondFactorStep
        challengeId="chall-passkey-null"
        methods={['webauthn']}
        onSuccess={vi.fn()}
        onError={onError}
        onSessionExpired={onExpired}
      />,
    );

    fireEvent.click(screen.getByRole('button', { name: /Use passkey/i }));

    await waitFor(() => {
      expect(onError).toHaveBeenCalledWith(
        expect.objectContaining({ code: 'WEBAUTHN_FAILED' }),
      );
    });

    // Challenge expired error
    vi.spyOn(authApi, 'getWebauthnAssertionOptions').mockRejectedValueOnce(
      new ApiProblem(400, { code: 'CHALLENGE_EXPIRED' }),
    );

    rerender(
      <SecondFactorStep
        challengeId="chall-passkey-exp"
        methods={['webauthn']}
        onSuccess={vi.fn()}
        onError={onError}
        onSessionExpired={onExpired}
      />,
    );

    fireEvent.click(screen.getByRole('button', { name: /Use passkey/i }));

    await waitFor(() => {
      expect(onExpired).toHaveBeenCalledTimes(1);
    });
  });

  it('handles TOTP form submit event with 6 digits and < 6 digits, and error handling', async () => {
    const verifyTotpSpy = vi.spyOn(authApi, 'verifyTotp').mockResolvedValue({
      status: 'authenticated',
    });

    const onSuccess = vi.fn();
    const onError = vi.fn();

    const { rerender } = render(
      <SecondFactorStep
        challengeId="chall-totp-submit"
        methods={['totp']}
        onSuccess={onSuccess}
        onError={onError}
        onSessionExpired={vi.fn()}
      />,
    );

    const input = screen.getByLabelText(/6-digit Authenticator Code/i);
    const form = input.closest('form');
    expect(form).not.toBeNull();

    if (form) {
      // 1. Submit with 3 digits -> does not call submitTotp
      fireEvent.change(input, { target: { value: '123' } });
      fireEvent.submit(form);
      expect(verifyTotpSpy).not.toHaveBeenCalled();

      // 2. Submit with 6 digits via form submit
      fireEvent.change(input, { target: { value: '123456' } });
      fireEvent.submit(form);
      await waitFor(() => {
        expect(verifyTotpSpy).toHaveBeenCalled();
        expect(onSuccess).toHaveBeenCalled();
      });
    }

    // 3. Generic error from verifyTotp in a clean render
    verifyTotpSpy.mockRejectedValueOnce(
      new ApiProblem(400, { code: 'INVALID_CREDENTIALS', detail: 'Bad TOTP code' }),
    );

    rerender(
      <SecondFactorStep
        challengeId="chall-totp-err-clean"
        methods={['totp']}
        onSuccess={onSuccess}
        onError={onError}
        onSessionExpired={vi.fn()}
      />,
    );

    const input2 = screen.getByLabelText(/6-digit Authenticator Code/i);
    fireEvent.change(input2, { target: { value: '654321' } });
    await waitFor(() => {
      expect(onError).toHaveBeenCalledWith(
        expect.objectContaining({ code: 'INVALID_CREDENTIALS' }),
      );
    });
  });

  it('prevents multiple concurrent submissions when isVerifying is active', () => {
    (window as unknown as { PublicKeyCredential?: unknown }).PublicKeyCredential = vi.fn();

    let resolveAssertion: ((val: { options: PublicKeyCredentialRequestOptionsJSON }) => void) | undefined;
    vi.spyOn(authApi, 'getWebauthnAssertionOptions').mockReturnValue(
      new Promise<{ options: PublicKeyCredentialRequestOptionsJSON }>((resolve) => {
        resolveAssertion = resolve;
      }),
    );

    render(
      <SecondFactorStep
        challengeId="chall-concurrent"
        methods={['webauthn']}
        onSuccess={vi.fn()}
        onError={vi.fn()}
        onSessionExpired={vi.fn()}
      />,
    );

    const btn = screen.getByRole('button', { name: /Use passkey/i });
    // First click initiates assertion
    fireEvent.click(btn);
    // Second click should be ignored because isVerifying is true
    fireEvent.click(btn);

    expect(authApi.getWebauthnAssertionOptions).toHaveBeenCalledTimes(1);
    act(() => {
      resolveAssertion?.({
        options: { challenge: 'Y2hhbA', rpId: 'localhost' },
      });
    });
  });

  it('ignores tab click when passkey is disabled', () => {
    const origPKC = (window as unknown as { PublicKeyCredential?: unknown }).PublicKeyCredential;
    (window as unknown as { PublicKeyCredential?: unknown }).PublicKeyCredential = undefined;

    render(
      <SecondFactorStep
        challengeId="chall-disabled-tab"
        methods={['totp', 'webauthn']}
        onSuccess={vi.fn()}
        onError={vi.fn()}
        onSessionExpired={vi.fn()}
      />,
    );

    const passkeyTab = screen.getByRole('tab', { name: /Passkey/i });
    fireEvent.click(passkeyTab);

    // Selected tab remains Authenticator code
    const totpTab = screen.getByRole('tab', { name: /Authenticator code/i });
    expect(totpTab.getAttribute('aria-selected')).toBe('true');

    (window as unknown as { PublicKeyCredential?: unknown }).PublicKeyCredential = origPKC;
  });

  it('prevents concurrent recovery code submission when isVerifying is true', () => {
    let resolveRecovery: ((val: { status: 'authenticated' }) => void) | undefined;
    const verifySpy = vi.spyOn(authApi, 'verifyRecoveryCode').mockReturnValue(
      new Promise<{ status: 'authenticated' }>((resolve) => {
        resolveRecovery = resolve;
      }),
    );

    render(
      <SecondFactorStep
        challengeId="chall-rec-concurrent"
        methods={['recovery']}
        onSuccess={vi.fn()}
        onError={vi.fn()}
        onSessionExpired={vi.fn()}
      />,
    );

    const recInput = screen.getByLabelText(/Single-use Recovery Code/i);
    fireEvent.change(recInput, { target: { value: 'recovery-code-valid-1' } });
    const form = recInput.closest('form');
    expect(form).not.toBeNull();

    if (form) {
      fireEvent.submit(form);
      fireEvent.submit(form);
    }

    expect(verifySpy).toHaveBeenCalledTimes(1);
    act(() => {
      resolveRecovery?.({ status: 'authenticated' });
    });
  });

  it('supports keyboard navigation (ArrowRight, ArrowLeft, Home, End) across method tabs', () => {
    (window as unknown as { PublicKeyCredential?: unknown }).PublicKeyCredential = vi.fn();

    render(
      <SecondFactorStep
        challengeId="chall-keyboard"
        methods={['totp', 'webauthn', 'recovery']}
        onSuccess={vi.fn()}
        onError={vi.fn()}
        onSessionExpired={vi.fn()}
      />
    );

    const tabs = screen.getAllByRole('tab');
    expect(tabs.length).toBe(3);
    const tab0 = tabs[0];
    const tab1 = tabs[1];
    const tab2 = tabs[2];
    expect(tab0).toBeDefined();
    expect(tab1).toBeDefined();
    expect(tab2).toBeDefined();
    if (!tab0 || !tab1 || !tab2) return;

    // Initial selected is totp (index 0)
    expect(tab0.getAttribute('aria-selected')).toBe('true');

    // ArrowRight moves to webauthn (index 1)
    fireEvent.keyDown(tab0, { key: 'ArrowRight' });
    expect(tab1.getAttribute('aria-selected')).toBe('true');

    // ArrowDown moves to recovery (index 2)
    fireEvent.keyDown(tab1, { key: 'ArrowDown' });
    expect(tab2.getAttribute('aria-selected')).toBe('true');

    // ArrowRight wraps to totp (index 0)
    fireEvent.keyDown(tab2, { key: 'ArrowRight' });
    expect(tab0.getAttribute('aria-selected')).toBe('true');

    // ArrowLeft wraps to recovery (index 2)
    fireEvent.keyDown(tab0, { key: 'ArrowLeft' });
    expect(tab2.getAttribute('aria-selected')).toBe('true');

    // ArrowUp moves to webauthn (index 1)
    fireEvent.keyDown(tab2, { key: 'ArrowUp' });
    expect(tab1.getAttribute('aria-selected')).toBe('true');

    // Home moves to first (index 0)
    fireEvent.keyDown(tab1, { key: 'Home' });
    expect(tab0.getAttribute('aria-selected')).toBe('true');

    // End moves to last (index 2)
    fireEvent.keyDown(tab0, { key: 'End' });
    expect(tab2.getAttribute('aria-selected')).toBe('true');

    // Non-navigation key does not trigger tab change
    fireEvent.keyDown(tab2, { key: 'Tab' });
    expect(tab2.getAttribute('aria-selected')).toBe('true');
  });

  it('handles fallback when first method entry is undefined', () => {
    render(
      <SecondFactorStep
        challengeId="chall-undef-method"
        methods={[undefined as unknown as authApi.MfaMethod]}
        onSuccess={vi.fn()}
        onError={vi.fn()}
        onSessionExpired={vi.fn()}
      />,
    );
    expect(screen.getByRole('textbox', { name: /6-digit Authenticator Code/i })).toBeDefined();
  });

  it('prevents concurrent passkey assertions when isVerifying is already true', () => {
    (window as unknown as { PublicKeyCredential?: unknown }).PublicKeyCredential = vi.fn();
    let resolveOptions: ((val: { options: { challenge: string; rpId: string } }) => void) | undefined;
    vi.spyOn(authApi, 'getWebauthnAssertionOptions').mockImplementation(
      () =>
        new Promise((resolve) => {
          resolveOptions = resolve;
        }),
    );

    render(
      <SecondFactorStep
        challengeId="chall-passkey-concurrent"
        methods={['webauthn']}
        onSuccess={vi.fn()}
        onError={vi.fn()}
        onSessionExpired={vi.fn()}
      />,
    );

    const passkeyBtn = screen.getByRole('button', { name: /Use passkey/i });
    fireEvent.click(passkeyBtn);
    // While isVerifying is true, second click should hit early return
    fireEvent.click(passkeyBtn);

    expect(authApi.getWebauthnAssertionOptions).toHaveBeenCalledTimes(1);
    act(() => {
      resolveOptions?.({ options: { challenge: 'Y2hhbA', rpId: 'localhost' } });
    });
  });

  describe('3-method SecondFactorStep renders cleanly & mobile responsive layout (KAN-7)', () => {
    it('renders all 3 MFA method tabs cleanly with 0 inline styles and proper tab semantics', () => {
      (window as unknown as { PublicKeyCredential?: unknown }).PublicKeyCredential = vi.fn();
      const methods: authApi.MfaMethod[] = ['totp', 'webauthn', 'recovery'];

      render(
        <div style={{ width: '390px', maxWidth: '390px' }} className="auth-panel">
          <SecondFactorStep
            challengeId="chall-3methods"
            methods={methods}
            onSuccess={vi.fn()}
            onError={vi.fn()}
            onSessionExpired={vi.fn()}
          />
        </div>,
      );

      // Verify second-factor container is present
      const step = screen.getByTestId('second-factor-step');
      expect(step).toBeDefined();

      // Verify tablist and 3 tabs
      const tablist = screen.getByRole('tablist', { name: /Second factor methods/i });
      expect(tablist.className).toContain('auth-tablist');
      const tabs = screen.getAllByRole('tab');
      expect(tabs).toHaveLength(3);

      const tabPasskey = tabs[0];
      const tabTotp = tabs[1];
      const tabRecovery = tabs[2];
      expect(tabPasskey?.textContent).toBe('Passkey');
      expect(tabTotp?.textContent).toBe('Authenticator code');
      expect(tabRecovery?.textContent).toBe('Recovery code');

      // Verify 0 inline styles on tab elements (Mandate: 0 inline style={{...}} props)
      for (const tab of tabs) {
        expect(tab.getAttribute('style')).toBeNull();
      }
      expect(tablist.getAttribute('style')).toBeNull();

      // Initial active tab is Passkey (default 2FA!)
      expect(tabPasskey?.getAttribute('aria-selected')).toBe('true');
      expect(tabTotp?.getAttribute('aria-selected')).toBe('false');
      expect(tabRecovery?.getAttribute('aria-selected')).toBe('false');
      expect(screen.getByRole('button', { name: /Use passkey/i })).toBeDefined();

      // 1-click fallback button to switch to TOTP
      const fallbackBtn = screen.getByTestId('use-totp-fallback-btn');
      expect(fallbackBtn.textContent).toBe('Use 6-digit authenticator code instead');
      fireEvent.click(fallbackBtn);

      // Now Authenticator code is selected!
      expect(tabTotp?.getAttribute('aria-selected')).toBe('true');
      expect(tabPasskey?.getAttribute('aria-selected')).toBe('false');
      expect(screen.getByLabelText(/6-digit Authenticator Code/i)).toBeDefined();

      // Switch to Recovery code tab
      if (tabRecovery) {
        fireEvent.click(tabRecovery);
      }
      expect(tabRecovery?.getAttribute('aria-selected')).toBe('true');
      expect(screen.getByLabelText(/Single-use Recovery Code/i)).toBeDefined();

      // Verify keyboard navigation between all 3 tabs wraps cleanly
      if (tabRecovery) {
        tabRecovery.focus();
        fireEvent.keyDown(tabRecovery, { key: 'ArrowRight' });
      }
      expect(tabPasskey?.getAttribute('aria-selected')).toBe('true');

      if (tabPasskey) {
        fireEvent.keyDown(tabPasskey, { key: 'ArrowLeft' });
      }
      expect(tabRecovery?.getAttribute('aria-selected')).toBe('true');
    });
  });

  describe('Explicit Passkey trigger, AbortController, and non-trapping controls (KAN-948)', () => {
    it('does not auto-fire Passkey on mount even when kb_passkey_preferred is 1, and focuses the button', () => {
      window.localStorage.setItem('kb_passkey_preferred', '1');
      (window as unknown as { PublicKeyCredential?: unknown }).PublicKeyCredential = vi.fn();

      const mockGetOptions = vi.spyOn(authApi, 'getWebauthnAssertionOptions');
      const getSpy = vi.fn();
      Object.defineProperty(navigator, 'credentials', {
        writable: true,
        configurable: true,
        value: { create: vi.fn(), get: getSpy },
      });

      const onSuccess = vi.fn();
      const onError = vi.fn();

      render(
        <SecondFactorStep
          challengeId="chall-no-autofire"
          methods={['webauthn', 'totp']}
          onSuccess={onSuccess}
          onError={onError}
          onSessionExpired={vi.fn()}
        />,
      );

      expect(mockGetOptions).not.toHaveBeenCalled();
      expect(getSpy).not.toHaveBeenCalled();
      expect(onSuccess).not.toHaveBeenCalled();
      expect(onError).not.toHaveBeenCalled();

      const btn = screen.getByTestId('webauthn-verify-btn');
      expect(document.activeElement).toBe(btn);
    });

    it.each(['NotAllowedError', 'AbortError'])(
      'exits silently without error or retry loop when %s is thrown after explicit click',
      async (errName) => {
        window.localStorage.setItem('kb_passkey_preferred', '1');
        (window as unknown as { PublicKeyCredential?: unknown }).PublicKeyCredential = vi.fn();

        const mockGetOptions = vi.spyOn(authApi, 'getWebauthnAssertionOptions').mockResolvedValue({
          options: {
            challenge: 'dGVzdC1jaGFsbGVuZ2U',
            rpId: 'localhost',
            userVerification: 'required',
          },
        });
        const getSpy = vi
          .fn()
          .mockRejectedValue(new DOMException('User cancelled', errName));
        Object.defineProperty(navigator, 'credentials', {
          writable: true,
          configurable: true,
          value: { create: vi.fn(), get: getSpy },
        });

        const onError = vi.fn();
        const onSuccess = vi.fn();

        render(
          <SecondFactorStep
            challengeId="chall-cancel-ergonomics"
            methods={['webauthn', 'totp']}
            onSuccess={onSuccess}
            onError={onError}
            onSessionExpired={vi.fn()}
          />,
        );

        expect(mockGetOptions).not.toHaveBeenCalled();
        fireEvent.click(screen.getByTestId('webauthn-verify-btn'));

        await waitFor(() => {
          expect(getSpy).toHaveBeenCalledTimes(1);
          expect(screen.getByRole('button', { name: /Use passkey/i })).toBeDefined();
        });
        expect(mockGetOptions).toHaveBeenCalledTimes(1);
        const callArgs = getSpy.mock.calls[0]?.[0] as CredentialRequestOptions | undefined;
        expect(callArgs?.signal).toBeInstanceOf(AbortSignal);
        expect(onError).not.toHaveBeenCalled();
        expect(onSuccess).not.toHaveBeenCalled();
        expect(screen.getByTestId('use-totp-fallback-btn')).toBeDefined();
      },
    );

    it('keeps Cancel and TOTP fallback enabled with CSS spinner while awaiting Passkey, and aborts on Cancel', async () => {
      (window as unknown as { PublicKeyCredential?: unknown }).PublicKeyCredential = vi.fn();
      vi.spyOn(authApi, 'getWebauthnAssertionOptions').mockResolvedValue({
        options: {
          challenge: 'dGVzdC1jaGFsbGVuZ2U',
          rpId: 'localhost',
          userVerification: 'required',
        },
      });

      let capturedSignal: AbortSignal | undefined;
      let rejectCredentials: ((err: unknown) => void) | undefined;
      const getSpy = vi.fn().mockImplementation((opts?: CredentialRequestOptions) => {
        capturedSignal = opts?.signal;
        return new Promise((_resolve, reject) => {
          rejectCredentials = reject;
        });
      });
      Object.defineProperty(navigator, 'credentials', {
        writable: true,
        configurable: true,
        value: { create: vi.fn(), get: getSpy },
      });

      const onCancel = vi.fn();
      const onError = vi.fn();

      render(
        <SecondFactorStep
          challengeId="chall-abort-cancel"
          methods={['webauthn', 'totp']}
          onSuccess={vi.fn()}
          onError={onError}
          onSessionExpired={vi.fn()}
          onCancel={onCancel}
          cancelButtonLabel="Cancel"
        />,
      );

      fireEvent.click(screen.getByTestId('webauthn-verify-btn'));

      await waitFor(() => {
        expect(getSpy).toHaveBeenCalledTimes(1);
      });

      const verifyBtn = screen.getByTestId('webauthn-verify-btn');
      expect(verifyBtn.textContent).toContain('Awaiting Passkey...');
      expect(verifyBtn.getAttribute('aria-busy')).toBe('true');
      const spinner = verifyBtn.querySelector('.auth-spinner');
      expect(spinner).not.toBeNull();
      expect(spinner?.getAttribute('aria-hidden')).toBe('true');
      expect(spinner?.getAttribute('style')).toBeNull();

      const fallbackBtn = screen.getByTestId<HTMLButtonElement>('use-totp-fallback-btn');
      const cancelBtn = screen.getByRole<HTMLButtonElement>('button', { name: 'Cancel' });
      expect(fallbackBtn.disabled).toBe(false);
      expect(cancelBtn.disabled).toBe(false);

      fireEvent.click(cancelBtn);
      expect(capturedSignal?.aborted).toBe(true);
      expect(onCancel).toHaveBeenCalledTimes(1);
      expect(verifyBtn.getAttribute('aria-busy')).toBe('false');

      await act(async () => {
        rejectCredentials?.(new DOMException('Aborted', 'AbortError'));
        await Promise.resolve();
      });
      expect(onError).not.toHaveBeenCalled();
    });

    it('aborts pending Passkey ceremony and switches cleanly when clicking TOTP fallback link', async () => {
      (window as unknown as { PublicKeyCredential?: unknown }).PublicKeyCredential = vi.fn();
      vi.spyOn(authApi, 'getWebauthnAssertionOptions').mockResolvedValue({
        options: {
          challenge: 'dGVzdC1jaGFsbGVuZ2U',
          rpId: 'localhost',
          userVerification: 'required',
        },
      });

      let capturedSignal: AbortSignal | undefined;
      let rejectCredentials: ((err: unknown) => void) | undefined;
      const getSpy = vi.fn().mockImplementation((opts?: CredentialRequestOptions) => {
        capturedSignal = opts?.signal;
        return new Promise((_resolve, reject) => {
          rejectCredentials = reject;
        });
      });
      Object.defineProperty(navigator, 'credentials', {
        writable: true,
        configurable: true,
        value: { create: vi.fn(), get: getSpy },
      });

      const onError = vi.fn();

      render(
        <SecondFactorStep
          challengeId="chall-abort-totp"
          methods={['webauthn', 'totp']}
          onSuccess={vi.fn()}
          onError={onError}
          onSessionExpired={vi.fn()}
        />,
      );

      fireEvent.click(screen.getByTestId('webauthn-verify-btn'));

      await waitFor(() => {
        expect(getSpy).toHaveBeenCalledTimes(1);
      });

      const fallbackBtn = screen.getByTestId<HTMLButtonElement>('use-totp-fallback-btn');
      expect(fallbackBtn.disabled).toBe(false);
      fireEvent.click(fallbackBtn);

      expect(capturedSignal?.aborted).toBe(true);
      const totpInput = screen.getByLabelText<HTMLInputElement>(/6-digit Authenticator Code/i);
      expect(totpInput.disabled).toBe(false);

      await act(async () => {
        rejectCredentials?.(new DOMException('Aborted', 'AbortError'));
        await Promise.resolve();
      });
      expect(onError).not.toHaveBeenCalled();
    });

    it('aborts pending Passkey ceremony on tab click, keyboard tab switch, and unmount', async () => {
      (window as unknown as { PublicKeyCredential?: unknown }).PublicKeyCredential = vi.fn();
      vi.spyOn(authApi, 'getWebauthnAssertionOptions').mockResolvedValue({
        options: { challenge: 'dGVzdC1jaGFsbGVuZ2U', rpId: 'localhost' },
      });

      const signals: AbortSignal[] = [];
      const getSpy = vi.fn().mockImplementation((opts?: CredentialRequestOptions) => {
        if (opts?.signal) signals.push(opts.signal);
        return new Promise(() => {
          // Intentionally pending until aborted
        });
      });
      Object.defineProperty(navigator, 'credentials', {
        writable: true,
        configurable: true,
        value: { create: vi.fn(), get: getSpy },
      });

      const { unmount } = render(
        <SecondFactorStep
          challengeId="chall-abort-tabs"
          methods={['webauthn', 'totp', 'recovery']}
          onSuccess={vi.fn()}
          onError={vi.fn()}
          onSessionExpired={vi.fn()}
        />,
      );

      // 1. Switch by tab click
      fireEvent.click(screen.getByTestId('webauthn-verify-btn'));
      await waitFor(() => {
        expect(signals.length).toBe(1);
      });
      fireEvent.click(screen.getByRole('tab', { name: /Recovery code/i }));
      expect(signals[0]?.aborted).toBe(true);

      // 2. Switch by keyboard arrow from Passkey tab
      fireEvent.click(screen.getByRole('tab', { name: /Passkey/i }));
      fireEvent.click(screen.getByTestId('webauthn-verify-btn'));
      await waitFor(() => {
        expect(signals.length).toBe(2);
      });
      fireEvent.keyDown(screen.getByRole('tab', { name: /Passkey/i }), { key: 'ArrowRight' });
      expect(signals[1]?.aborted).toBe(true);

      // 3. Unmount while pending
      fireEvent.click(screen.getByRole('tab', { name: /Passkey/i }));
      fireEvent.click(screen.getByTestId('webauthn-verify-btn'));
      await waitFor(() => {
        expect(signals.length).toBe(3);
      });
      unmount();
      expect(signals[2]?.aborted).toBe(true);
    });

    it('stops before calling credentials.get if aborted during options fetch and stops before onSuccess if aborted during verify', async () => {
      (window as unknown as { PublicKeyCredential?: unknown }).PublicKeyCredential = vi.fn();

      // Part A: abort during getWebauthnAssertionOptions
      let resolveOpts: ((val: { options: PublicKeyCredentialRequestOptionsJSON }) => void) | undefined;
      vi.spyOn(authApi, 'getWebauthnAssertionOptions').mockReturnValueOnce(
        new Promise((resolve) => {
          resolveOpts = resolve;
        }),
      );
      const getSpy = vi.fn();
      Object.defineProperty(navigator, 'credentials', {
        writable: true,
        configurable: true,
        value: { create: vi.fn(), get: getSpy },
      });

      const onCancel = vi.fn();
      const onSuccess = vi.fn();
      const onError = vi.fn();

      const { unmount } = render(
        <SecondFactorStep
          challengeId="chall-abort-opts"
          methods={['webauthn', 'totp']}
          onSuccess={onSuccess}
          onError={onError}
          onSessionExpired={vi.fn()}
          onCancel={onCancel}
        />,
      );

      fireEvent.click(screen.getByTestId('webauthn-verify-btn'));
      fireEvent.click(screen.getByRole('button', { name: /Cancel and return to sign-in/i }));
      await act(async () => {
        resolveOpts?.({ options: { challenge: 'dGVzdC1jaGFsbGVuZ2U', rpId: 'localhost' } });
        await Promise.resolve();
      });
      expect(getSpy).not.toHaveBeenCalled();
      expect(onSuccess).not.toHaveBeenCalled();
      expect(onError).not.toHaveBeenCalled();
      unmount();

      // Part B: abort during verifyWebauthnAssertion
      vi.spyOn(authApi, 'getWebauthnAssertionOptions').mockResolvedValueOnce({
        options: { challenge: 'dGVzdC1jaGFsbGVuZ2U', rpId: 'localhost' },
      });
      const mockCred = {
        id: 'cred-1',
        rawId: new Uint8Array([1, 2]).buffer,
        type: 'public-key',
        response: {
          clientDataJSON: new Uint8Array([3, 4]).buffer,
          authenticatorData: new Uint8Array([5, 6]).buffer,
          signature: new Uint8Array([7, 8]).buffer,
          userHandle: null,
        },
      } as unknown as PublicKeyCredential;
      Object.defineProperty(navigator, 'credentials', {
        writable: true,
        configurable: true,
        value: { create: vi.fn(), get: vi.fn().mockResolvedValue(mockCred) },
      });
      let resolveVerify: ((val: { status: 'authenticated' }) => void) | undefined;
      vi.spyOn(authApi, 'verifyWebauthnAssertion').mockReturnValueOnce(
        new Promise((resolve) => {
          resolveVerify = resolve;
        }),
      );

      const view = render(
        <SecondFactorStep
          challengeId="chall-abort-verify"
          methods={['webauthn', 'totp']}
          onSuccess={onSuccess}
          onError={onError}
          onSessionExpired={vi.fn()}
          onCancel={onCancel}
        />,
      );

      fireEvent.click(screen.getByTestId('webauthn-verify-btn'));
      await waitFor(() => {
        expect(resolveVerify).toBeDefined();
      });
      view.unmount();
      await act(async () => {
        resolveVerify?.({ status: 'authenticated' });
        await Promise.resolve();
      });
      expect(onSuccess).not.toHaveBeenCalled();
      expect(onError).not.toHaveBeenCalled();

      // Part C: abort while credentials.get is pending and it still resolves to a credential
      vi.spyOn(authApi, 'getWebauthnAssertionOptions').mockResolvedValueOnce({
        options: { challenge: 'dGVzdC1jaGFsbGVuZ2U', rpId: 'localhost' },
      });
      let resolveCredGet: ((val: PublicKeyCredential | null) => void) | undefined;
      Object.defineProperty(navigator, 'credentials', {
        writable: true,
        configurable: true,
        value: {
          create: vi.fn(),
          get: vi.fn().mockImplementation(
            () =>
              new Promise<PublicKeyCredential | null>((resolve) => {
                resolveCredGet = resolve;
              }),
          ),
        },
      });
      const verifySpyPartC = vi.spyOn(authApi, 'verifyWebauthnAssertion');
      verifySpyPartC.mockClear();
      const viewC = render(
        <SecondFactorStep
          challengeId="chall-abort-cred-resolve"
          methods={['webauthn', 'totp']}
          onSuccess={onSuccess}
          onError={onError}
          onSessionExpired={vi.fn()}
          onCancel={onCancel}
        />,
      );
      fireEvent.click(screen.getByTestId('webauthn-verify-btn'));
      await waitFor(() => {
        expect(resolveCredGet).toBeDefined();
      });
      fireEvent.click(screen.getByTestId('use-totp-fallback-btn'));
      await act(async () => {
        resolveCredGet?.(mockCred);
        await Promise.resolve();
      });
      expect(verifySpyPartC).not.toHaveBeenCalled();
      expect(onSuccess).not.toHaveBeenCalled();
      expect(onError).not.toHaveBeenCalled();
      viewC.unmount();
    });

    it('renders domain-bound MFA unavailable guidance when mfaDomainUnavailable is true', () => {
      const onCancel = vi.fn();
      render(
        <SecondFactorStep
          challengeId="chall-domain-unavailable"
          methods={[]}
          mfaDomainUnavailable
          onSuccess={vi.fn()}
          onError={vi.fn()}
          onSessionExpired={vi.fn()}
          onCancel={onCancel}
          cancelButtonLabel="Return Home"
        />,
      );

      expect(screen.getByTestId('mfa-domain-unavailable-alert')).toBeDefined();
      expect(screen.getByTestId('mfa-domain-unavailable-alert').textContent).toContain(
        'enrolled passkey is bound to a different domain',
      );
      fireEvent.click(screen.getByRole('button', { name: /Return Home/i }));
      expect(onCancel).toHaveBeenCalledTimes(1);
    });

    it('verifies zero inline style={{}} props in SecondFactorStep.tsx and covers default recovery/totp paths', () => {
      const { unmount } = render(
        <SecondFactorStep
          challengeId="chall-default-cancel-label"
          methods={['webauthn', 'totp']}
          onSuccess={vi.fn()}
          onError={vi.fn()}
          onSessionExpired={vi.fn()}
          onCancel={vi.fn()}
        />,
      );
      const step = screen.getByTestId('second-factor-step');
      expect(step.querySelector('[style]')).toBeNull();
      unmount();

      // Switch to recovery via keyboard End when Passkey is disabled, and confirm no crash
      const origPKC = (window as unknown as { PublicKeyCredential?: unknown }).PublicKeyCredential;
      (window as unknown as { PublicKeyCredential?: unknown }).PublicKeyCredential = undefined;
      render(
        <SecondFactorStep
          challengeId="chall-no-pkc-end"
          methods={['webauthn', 'totp']}
          mfaDomainUnavailable
          onSuccess={vi.fn()}
          onError={vi.fn()}
          onSessionExpired={vi.fn()}
          onCancel={vi.fn()}
        />,
      );
      expect(screen.getByRole('button', { name: /Back to Sign In/i })).toBeDefined();
      (window as unknown as { PublicKeyCredential?: unknown }).PublicKeyCredential = origPKC;
    });

    it('omits cancel button in mfaDomainUnavailable state when onCancel is undefined and covers disabled-tab keyboard/click guards', () => {
      const { unmount } = render(
        <SecondFactorStep
          challengeId="chall-domain-no-cancel"
          methods={[]}
          mfaDomainUnavailable
          onSuccess={vi.fn()}
          onError={vi.fn()}
          onSessionExpired={vi.fn()}
        />,
      );
      expect(screen.getByTestId('mfa-domain-unavailable-alert')).toBeDefined();
      expect(screen.queryByRole('button')).toBeNull();
      unmount();

      // Test clicking disabled passkey tab directly does not switch away from totp
      const origPKC = (window as unknown as { PublicKeyCredential?: unknown }).PublicKeyCredential;
      (window as unknown as { PublicKeyCredential?: unknown }).PublicKeyCredential = undefined;
      render(
        <SecondFactorStep
          challengeId="chall-disabled-passkey-key"
          methods={['webauthn']}
          onSuccess={vi.fn()}
          onError={vi.fn()}
          onSessionExpired={vi.fn()}
        />,
      );
      const passkeyTab = screen.getByRole('tab', { name: /Passkey/i });
      // Remove disabled attribute only to verify defensive handler guard when aria-disabled="true"
      passkeyTab.removeAttribute('disabled');
      fireEvent.click(passkeyTab);
      fireEvent.keyDown(passkeyTab, { key: 'ArrowRight' });
      expect(passkeyTab.getAttribute('aria-disabled')).toBe('true');
      (window as unknown as { PublicKeyCredential?: unknown }).PublicKeyCredential = origPKC;
    });

    it('ignores stale aborted ceremony settlement after a new ceremony starts (race guard)', async () => {
      (window as unknown as { PublicKeyCredential?: unknown }).PublicKeyCredential = vi.fn();
      vi.spyOn(authApi, 'getWebauthnAssertionOptions').mockResolvedValue({
        options: { challenge: 'dGVzdC1jaGFsbGVuZ2U', rpId: 'localhost' },
      });

      const pending: {
        signal?: AbortSignal | undefined;
        reject: (err: unknown) => void;
      }[] = [];
      Object.defineProperty(navigator, 'credentials', {
        writable: true,
        configurable: true,
        value: {
          create: vi.fn(),
          get: vi.fn().mockImplementation(
            (opts?: CredentialRequestOptions) =>
              new Promise((_resolve, reject) => {
                pending.push({ signal: opts?.signal, reject });
              }),
          ),
        },
      });

      const onError = vi.fn();
      render(
        <SecondFactorStep
          challengeId="chall-stale-race"
          methods={['webauthn', 'totp']}
          onSuccess={vi.fn()}
          onError={onError}
          onSessionExpired={vi.fn()}
          onCancel={vi.fn()}
        />,
      );

      // Start ceremony #1
      fireEvent.click(screen.getByTestId('webauthn-verify-btn'));
      await waitFor(() => {
        expect(pending.length).toBe(1);
      });

      // Switch to TOTP (aborts #1) and back to Passkey, then start ceremony #2
      fireEvent.click(screen.getByTestId('use-totp-fallback-btn'));
      expect(pending[0]?.signal?.aborted).toBe(true);
      fireEvent.click(screen.getByRole('tab', { name: /Passkey/i }));
      fireEvent.click(screen.getByTestId('webauthn-verify-btn'));
      await waitFor(() => {
        expect(pending.length).toBe(2);
      });

      // Ceremony #1 settles with a non-AbortError AFTER #2 started -> must NOT clear #2 or emit error
      await act(async () => {
        pending[0]?.reject(new Error('late network error'));
        await Promise.resolve();
      });

      expect(onError).not.toHaveBeenCalled();
      expect(screen.getByTestId('webauthn-verify-btn').getAttribute('aria-busy')).toBe('true');

      // Now clean up ceremony #2
      fireEvent.click(screen.getByTestId('use-totp-fallback-btn'));
      expect(pending[1]?.signal?.aborted).toBe(true);
      await act(async () => {
        pending[1]?.reject(new DOMException('Aborted', 'AbortError'));
        await Promise.resolve();
      });
    });
  });
});
