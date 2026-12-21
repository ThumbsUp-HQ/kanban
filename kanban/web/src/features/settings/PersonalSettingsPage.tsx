// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import React, { useState, useRef, useEffect, useCallback, useMemo, type JSX, type SyntheticEvent } from 'react';
import { Link, useLocation, useSearchParams } from 'react-router';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { Callout } from '../../components/ui/Callout';
import {
  fetchMyProfile,
  updateMyProfile,
  uploadAvatar,
  deleteAvatar,
  changePassword,
  fetchMfaStatus,
  fetchPasskeys,
  renamePasskey,
  deletePasskey,
  fetchWebauthnAuthenticationOptions,
  verifyWebauthnAuthentication,
  enrollTotp,
  confirmTotp,
  deleteTotp,
  regenerateRecoveryCodes,
  fetchExternalIdentities,
  unlinkIdentity,
  startLinkIdentity,
  linkLdapIdentity,
  type UserProfileResponse,
  type WebauthnCredentialItem,
  type MfaStatusResponse,
  type ExternalIdentityItem,
} from './personalSettingsApi';
import { fetchAuthCards, type AuthCardsResponse, type AuthCard } from '../auth/authApi';
import { isAal2StepUpCancelled } from '../../api/client';
import {
  isWebAuthnSupported,
  prepareRequestOptions,
  serializeAssertionCredential,
} from '../auth/webauthn';
import { PasskeyEnrollModal } from './PasskeyEnrollModal';
import { AdvancedSection } from '../../ui/AdvancedSection';
import { ApiProblem } from '../../api/problem';
import { copyToClipboard } from '../../utils/clipboard';
import { qk } from '../../api/queryKeys';
import { FieldHelpHint } from '../../components/help/FieldHelpHint';
import { AvatarCropModal } from './AvatarCropModal';
import { UserAvatar } from '../../components/user/UserAvatar';
import { AvatarLightboxModal } from './AvatarLightboxModal';
import { AgentOnboardingPromptCard } from './AgentOnboardingPromptCard';
import { StudioDocLink } from '../../components/help/StudioDocLink';
import { handleRovingTablistKeyDown } from '../../utils/rovingTablist';
import { TrophyYardPanel } from '../achievements/TrophyYardPanel';
import {
  clearSilentUnread,
  useSilentAchievementUnreadCount,
} from '../achievements/silentUnreadStore';
import './PersonalSettingsPage.css';

// IANA Timezones list
const TIMEZONES = [
  'UTC',
  'America/New_York',
  'America/Chicago',
  'America/Denver',
  'America/Los_Angeles',
  'America/Anchorage',
  'America/Honolulu',
  'Europe/London',
  'Europe/Paris',
  'Europe/Berlin',
  'Asia/Tokyo',
  'Asia/Shanghai',
  'Asia/Kolkata',
  'Asia/Dubai',
  'Australia/Sydney',
];

const ALL_TIMEZONES: string[] = (() => {
  const set = new Set<string>(TIMEZONES);
  /* v8 ignore start */
  try {
    if (
      typeof Intl !== 'undefined' &&
      typeof (Intl as unknown as { supportedValuesOf?: (key: string) => string[] }).supportedValuesOf ===
        'function'
    ) {
      const supported = (
        Intl as unknown as { supportedValuesOf: (key: string) => string[] }
      ).supportedValuesOf('timeZone');
      if (Array.isArray(supported)) {
        for (const tz of supported) {
          set.add(tz);
        }
      }
    }
  } catch {
    // Graceful fallback for older environments
  }
  /* v8 ignore stop */
  return Array.from(set);
})();

export function PersonalSettingsPage(): JSX.Element {
  const queryClient = useQueryClient();
  const [searchParams, setSearchParams] = useSearchParams();
  const location = useLocation();
  const activeTab: 'profile' | 'achievements' =
    searchParams.get('tab') === 'achievements' ? 'achievements' : 'profile';
  const isOnboardingPassword = searchParams.get('onboarding') === 'password';
  const highlightedSlug = location.hash.length > 1 ? location.hash.slice(1) : undefined;
  const silentUnreadCount = useSilentAchievementUnreadCount();

  useEffect(() => {
    if (activeTab === 'achievements' && silentUnreadCount > 0) {
      clearSilentUnread();
    }
  }, [activeTab, silentUnreadCount]);

  const handleTabChange = (nextTab: 'profile' | 'achievements'): void => {
    setSearchParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        next.set('tab', nextTab);
        return next;
      },
      { replace: true },
    );
  };

  // Notification state
  const [successMsg, setSuccessMsg] = useState<string | null>(() => {
    /* v8 ignore next */
    if (typeof window === 'undefined') return null;
    const params = new URLSearchParams(window.location.search);
    const linkedSlug = params.get('linked');
    if (linkedSlug) {
      return `Account successfully linked (${linkedSlug}).`;
    }
    return null;
  });
  const [errorMsg, setErrorMsg] = useState<string | null>(() => {
    /* v8 ignore next */
    if (typeof window === 'undefined') return null;
    const params = new URLSearchParams(window.location.search);
    const linkErrorCode = params.get('link_error');
    if (linkErrorCode) {
      if (linkErrorCode === 'IDENTITY_ALREADY_LINKED') {
        return 'External identity is already linked to another account.';
      }
      return `Failed to link external identity (${linkErrorCode}).`;
    }
    return null;
  });
  const [passkeyVerifiedBanner, setPasskeyVerifiedBanner] = useState<string | null>(null);

  // Form states (controlled with fallback to profile)
  const [displayNameInput, setDisplayNameInput] = useState<string | null>(null);
  const [timezoneInput, setTimezoneInput] = useState<string | null>(null);
  const [timezoneFilter, setTimezoneFilter] = useState('');

  // Password state
  const [currentPassword, setCurrentPassword] = useState('');
  const [newPassword, setNewPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [showCurrentPw, setShowCurrentPw] = useState(false);
  const [showNewPw, setShowNewPw] = useState(false);
  const [onboardingPasswordRotated, setOnboardingPasswordRotated] = useState(false);
  const changePasswordSectionRef = useRef<HTMLElement | null>(null);
  const currentPasswordInputRef = useRef<HTMLInputElement | null>(null);
  const onboardingScrolledRef = useRef(false);

  // Modals state
  const [recoveryModalCodes, setRecoveryModalCodes] = useState<string[] | null>(null);
  const [recoveryCodesCopied, setRecoveryCodesCopied] = useState(false);
  const [totpSetupStep, setTotpSetupStep] = useState<{
    provisioning_uri?: string | undefined;
    secret?: string | undefined;
  } | null>(null);
  const [totpVerificationCode, setTotpVerificationCode] = useState('');
  const [editingPasskey, setEditingPasskey] = useState<WebauthnCredentialItem | null>(null);
  const [passkeyNickname, setPasskeyNickname] = useState('');
  const [enrollModal, setEnrollModal] = useState<{
    isOpen: boolean;
    initialAttachment: 'platform' | 'cross-platform';
  }>({ isOpen: false, initialAttachment: 'platform' });
  const [testingPasskeyId, setTestingPasskeyId] = useState<string | null>(null);

  const isSecure = typeof window !== 'undefined' && window.isSecureContext;
  const isSupported = isWebAuthnSupported();


  // Avatar crop modal and lightbox states
  const [cropFile, setCropFile] = useState<File | null>(null);
  const [isLightboxOpen, setIsLightboxOpen] = useState(false);
  const [validAvatarUrl, setValidAvatarUrl] = useState<string | null>(null);

  const fileInputRef = useRef<HTMLInputElement>(null);

  // Data fetching
  const { data: profile, isLoading: isProfileLoading } = useQuery<UserProfileResponse>({
    queryKey: ['myProfile'],
    queryFn: fetchMyProfile,
  });

  useEffect(() => {
    if (!isOnboardingPassword || activeTab !== 'profile' || isProfileLoading) {
      return;
    }
    if (onboardingScrolledRef.current) {
      return;
    }
    onboardingScrolledRef.current = true;
    const prefersReducedMotion =
      typeof window !== 'undefined' &&
      typeof window.matchMedia === 'function' &&
      window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    if (typeof changePasswordSectionRef.current?.scrollIntoView === 'function') {
      changePasswordSectionRef.current.scrollIntoView({
        behavior: prefersReducedMotion ? 'auto' : 'smooth',
        block: 'start',
      });
    }
    currentPasswordInputRef.current?.focus();
  }, [isOnboardingPassword, activeTab, isProfileLoading]);

  const currentAvatarUrl = profile?.avatar_url ?? null;
  const hasValidAvatar = Boolean(currentAvatarUrl && validAvatarUrl === currentAvatarUrl);
  const handleAvatarValidChange = useCallback(
    (valid: boolean) => {
      setValidAvatarUrl(valid && currentAvatarUrl ? currentAvatarUrl : null);
      if (!valid) {
        setIsLightboxOpen(false);
      }
    },
    [currentAvatarUrl],
  );

  const { data: mfaStatus } = useQuery<MfaStatusResponse>({
    queryKey: ['myMfaStatus'],
    queryFn: fetchMfaStatus,
  });

  const { data: passkeys } = useQuery<WebauthnCredentialItem[]>({
    queryKey: ['myPasskeys'],
    queryFn: fetchPasskeys,
  });

  const { data: identities } = useQuery<ExternalIdentityItem[]>({
    queryKey: ['myIdentities'],
    queryFn: fetchExternalIdentities,
  });

  const { data: authCardsData } = useQuery<AuthCardsResponse>({
    queryKey: ['publicAuthCards'],
    queryFn: fetchAuthCards,
  });

  const [ldapModalCard, setLdapModalCard] = useState<AuthCard | null>(null);
  const [ldapUsername, setLdapUsername] = useState('');
  const [ldapPassword, setLdapPassword] = useState('');
  const [isSubmittingLdap, setIsSubmittingLdap] = useState(false);
  const [ldapErrorMsg, setLdapErrorMsg] = useState<string | null>(null);
  const ldapTriggerRef = useRef<HTMLElement | null>(null);
  const ldapUsernameInputRef = useRef<HTMLInputElement>(null);

  const closeLdapModal = useCallback(() => {
    setLdapModalCard(null);
    setLdapUsername('');
    setLdapPassword('');
    setLdapErrorMsg(null);
    ldapTriggerRef.current?.focus();
  }, []);

  useEffect(() => {
    if (ldapModalCard) {
      const timer = setTimeout(() => {
        ldapUsernameInputRef.current?.focus();
      }, 0);
      return () => {
        clearTimeout(timer);
      };
    }
  }, [ldapModalCard]);

  useEffect(() => {
    if (!ldapModalCard) return;
    const handleKeyDown = (e: KeyboardEvent): void => {
      if (e.key === 'Escape' && !isSubmittingLdap) {
        e.preventDefault();
        closeLdapModal();
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => {
      window.removeEventListener('keydown', handleKeyDown);
    };
  }, [ldapModalCard, isSubmittingLdap, closeLdapModal]);

  useEffect(() => {
    /* v8 ignore next */
    if (typeof window === 'undefined') return;
    const params = new URLSearchParams(window.location.search);
    if (params.get('linked') || params.get('link_error')) {
      const cleanUrl = window.location.pathname;
      window.history.replaceState({}, '', cleanUrl);
    }
  }, []);

  const currentDisplayName = displayNameInput ?? profile?.display_name ?? '';
  const currentTimezone = timezoneInput ?? profile?.timezone ?? 'UTC';

  const filteredTimezones = useMemo(() => {
    const query = timezoneFilter.trim().toLowerCase();
    let list = ALL_TIMEZONES;
    if (currentTimezone && !list.includes(currentTimezone)) {
      list = [currentTimezone, ...list];
    }
    if (!query) return list;
    return list.filter((tz) => tz.toLowerCase().includes(query));
  }, [timezoneFilter, currentTimezone]);

  const handleAutoDetectTimezone = () => {
    try {
      const detected = Intl.DateTimeFormat().resolvedOptions().timeZone;
      /* v8 ignore next */
      if (detected) {
        setTimezoneInput(detected);
      }
    /* v8 ignore next 3 */
    } catch {
      // Graceful fallback
    }
  };

  const handleInterceptAal2 = (err: unknown, retryAction?: () => Promise<void>): boolean => {
    const isCancelled = isAal2StepUpCancelled(err);
    /* v8 ignore next 3 */
    if (!isCancelled && typeof retryAction === 'undefined') {
      return false;
    }
    return isCancelled;
  };

  const handleTestKey = async (cred: WebauthnCredentialItem): Promise<void> => {
    setTestingPasskeyId(cred.id);
    setErrorMsg(null);
    try {
      const optionsJson = await fetchWebauthnAuthenticationOptions();

      // Scope allowCredentials to the clicked credential if returned
      if (optionsJson.allowCredentials && optionsJson.allowCredentials.length > 0) {
        const targetId = cred.credential_id ?? cred.id;
        const scoped = optionsJson.allowCredentials.filter(
          (c) => c.id === targetId || c.id === cred.id,
        );
        if (scoped.length > 0) {
          optionsJson.allowCredentials = scoped;
        }
      }

      const requestOptions = prepareRequestOptions(optionsJson);

      const assertion = (await navigator.credentials.get({
        publicKey: requestOptions,
      })) as PublicKeyCredential | null;

      if (!assertion) {
        throw new Error('WebAuthn assertion was cancelled.');
      }

      const serialized = serializeAssertionCredential(assertion);
      const verifyRes = await verifyWebauthnAuthentication({ credential: serialized });

      if (
        verifyRes.credential_id &&
        verifyRes.credential_id !== cred.id &&
        (!cred.credential_id || verifyRes.credential_id !== cred.credential_id)
      ) {
        throw new Error('A different credential responded than the one tested.');
      }

      const credName = cred.nickname && cred.nickname.length > 0 ? cred.nickname : 'Passkey';
      const successText = `👍 Key verified (${credName})`;
      setPasskeyVerifiedBanner(successText);
      setSuccessMsg(successText);
      setErrorMsg(null);
      void queryClient.invalidateQueries({ queryKey: ['myPasskeys'] });
    } catch (err: unknown) {
      if (handleInterceptAal2(err, () => handleTestKey(cred))) {
        return;
      }
      if (err instanceof Error && err.name === 'NotAllowedError') {
        setErrorMsg('Key verification was cancelled or timed out.');
      } else if (err instanceof ApiProblem) {
        setErrorMsg(err.detail ?? err.title ?? 'Key verification failed.');
      } else if (err instanceof Error) {
        setErrorMsg(err.message.length > 0 ? err.message : 'Key verification failed.');
      } else {
        setErrorMsg('Key verification failed.');
      }
    } finally {
      setTestingPasskeyId(null);
    }
  };

  // Mutations
  const updateProfileMutation = useMutation({
    mutationFn: updateMyProfile,
    onSuccess: (updated) => {
      queryClient.setQueryData(['myProfile'], updated);
      setSuccessMsg('Profile updated successfully.');
      setErrorMsg(null);
    },
    onError: (err) => {
      setErrorMsg(err instanceof Error ? err.message : 'Failed to update profile.');
    },
  });

  const uploadAvatarMutation = useMutation({
    mutationFn: uploadAvatar,
    onSuccess: (updated) => {
      queryClient.setQueryData(['myProfile'], (prev: UserProfileResponse | undefined) =>
        prev ? { ...prev, ...updated } : updated,
      );
      void queryClient.invalidateQueries({ queryKey: ['myProfile'] });
      void queryClient.invalidateQueries({ queryKey: qk.me() });
      void queryClient.invalidateQueries({ queryKey: ['auth', 'me'] });
      setSuccessMsg('Avatar uploaded successfully.');
      setErrorMsg(null);
    },
    onError: (err) => {
      setErrorMsg(err instanceof Error ? err.message : 'Failed to upload avatar.');
    },
  });

  const deleteAvatarMutation = useMutation({
    mutationFn: deleteAvatar,
    onSuccess: (updated) => {
      queryClient.setQueryData(['myProfile'], (prev: UserProfileResponse | undefined) =>
        prev ? { ...prev, ...updated } : updated,
      );
      void queryClient.invalidateQueries({ queryKey: ['myProfile'] });
      void queryClient.invalidateQueries({ queryKey: qk.me() });
      void queryClient.invalidateQueries({ queryKey: ['auth', 'me'] });
      setSuccessMsg('Avatar removed.');
      setErrorMsg(null);
    },
    onError: (err) => {
      setErrorMsg(err instanceof Error ? err.message : 'Failed to delete avatar.');
    },
  });

  const handleProfileSubmit = (e: SyntheticEvent): void => {
    e.preventDefault();
    updateProfileMutation.mutate({ display_name: currentDisplayName, timezone: currentTimezone });
  };

  const handleAvatarFileChange = (e: React.ChangeEvent<HTMLInputElement>): void => {
    const file = e.target.files?.[0];
    if (!file) return;

    if (file.type === 'image/svg+xml' || ((file.name as string | undefined) ?? '').toLowerCase().endsWith('.svg')) {
      setErrorMsg('SVG avatars are rejected for security. Please upload PNG, JPEG, or WebP.');
      e.target.value = '';
      return;
    }

    if (file.size > 2 * 1024 * 1024) {
      setErrorMsg('Avatar file size exceeds 2 MiB limit.');
      e.target.value = '';
      return;
    }

    setCropFile(file);
    e.target.value = '';
  };

  const handlePasswordSubmit = async (e: SyntheticEvent): Promise<void> => {
    e.preventDefault();
    if (newPassword !== confirmPassword) {
      setErrorMsg('New passwords do not match.');
      return;
    }

    const minLength = profile?.is_server_admin ? 14 : 12;
    if (newPassword.length < minLength) {
      setErrorMsg(`Password must be at least ${String(minLength)} characters.`);
      return;
    }

    const action = async (): Promise<void> => {
      try {
        await changePassword({ current_password: currentPassword, new_password: newPassword });
        setSuccessMsg('Password updated successfully. Other active sessions revoked.');
        setErrorMsg(null);
        setCurrentPassword('');
        setNewPassword('');
        setConfirmPassword('');
        if (isOnboardingPassword) {
          setOnboardingPasswordRotated(true);
          setSearchParams(
            (prev) => {
              const next = new URLSearchParams(prev);
              next.delete('onboarding');
              return next;
            },
            { replace: true },
          );
        }
      } catch (err) {
        if (!handleInterceptAal2(err, action)) {
          setErrorMsg(err instanceof Error ? err.message : 'Failed to change password.');
        }
      }
    };

    await action();
  };

  const handleStartTotpEnroll = async (): Promise<void> => {
    const action = async (): Promise<void> => {
      try {
        const res = await enrollTotp();
        setTotpSetupStep({
          provisioning_uri: res.provisioning_uri ?? res.otpauth_url,
          secret: res.secret,
        });
      } catch (err) {
        if (!handleInterceptAal2(err, action)) {
          setErrorMsg(err instanceof Error ? err.message : 'Failed to initiate TOTP setup.');
        }
      }
    };
    await action();
  };

  const handleConfirmTotp = async (e: SyntheticEvent): Promise<void> => {
    e.preventDefault();
    try {
      const res = await confirmTotp(totpVerificationCode);
      setTotpSetupStep(null);
      setTotpVerificationCode('');
      setSuccessMsg('Two-factor authentication enabled successfully.');
      setErrorMsg(null);
      void queryClient.invalidateQueries({ queryKey: ['myMfaStatus'] });
      if (res.recovery_codes.length > 0) {
        setRecoveryModalCodes(res.recovery_codes);
      }
    } catch (err: unknown) {
      /* v8 ignore next */
      if (isAal2StepUpCancelled(err)) return;
      setErrorMsg(err instanceof Error ? err.message : 'Invalid TOTP code.');
    }
  };

  const handleDisableTotp = async (): Promise<void> => {
    if (!window.confirm('Are you sure you want to disable Authenticator App (TOTP)?')) return;
    const action = async (): Promise<void> => {
      try {
        await deleteTotp();
        setSuccessMsg('TOTP disabled.');
        setErrorMsg(null);
        void queryClient.invalidateQueries({ queryKey: ['myMfaStatus'] });
      } catch (err) {
        if (!handleInterceptAal2(err, action)) {
          setErrorMsg(err instanceof Error ? err.message : 'Failed to disable TOTP.');
        }
      }
    };
    await action();
  };

  const handleRegenerateRecoveryCodes = async (): Promise<void> => {
    if (!window.confirm('Regenerating codes will invalidate any existing recovery codes. Continue?')) return;
    const action = async (): Promise<void> => {
      try {
        const res = await regenerateRecoveryCodes();
        setRecoveryModalCodes(res.recovery_codes);
        setSuccessMsg('Generated 10 new one-time recovery codes.');
        setErrorMsg(null);
        void queryClient.invalidateQueries({ queryKey: ['myMfaStatus'] });
      } catch (err) {
        if (!handleInterceptAal2(err, action)) {
          setErrorMsg(err instanceof Error ? err.message : 'Failed to regenerate recovery codes.');
        }
      }
    };
    await action();
  };

  const handleRenamePasskey = async (e: SyntheticEvent): Promise<void> => {
    e.preventDefault();
    /* v8 ignore next */
    if (!editingPasskey) return;
    try {
      await renamePasskey(editingPasskey.id, passkeyNickname);
      setEditingPasskey(null);
      setPasskeyNickname('');
      setSuccessMsg('Passkey renamed.');
      setErrorMsg(null);
      void queryClient.invalidateQueries({ queryKey: ['myPasskeys'] });
    } catch (err: unknown) {
      /* v8 ignore next */
      if (isAal2StepUpCancelled(err)) return;
      setErrorMsg(err instanceof Error ? err.message : 'Failed to rename passkey.');
    }
  };

  const handleDeletePasskey = async (credentialId: string): Promise<void> => {
    if (!window.confirm('Are you sure you want to delete this passkey?')) return;
    const action = async (): Promise<void> => {
      try {
        await deletePasskey(credentialId);
        setSuccessMsg('Passkey removed.');
        setErrorMsg(null);
        void queryClient.invalidateQueries({ queryKey: ['myPasskeys'] });
        void queryClient.invalidateQueries({ queryKey: ['myMfaStatus'] });
      } catch (err) {
        if (!handleInterceptAal2(err, action)) {
          setErrorMsg(err instanceof Error ? err.message : 'Failed to delete passkey.');
        }
      }
    };
    await action();
  };

  const handleUnlinkIdentity = async (identityId: string): Promise<void> => {
    if (!window.confirm('Are you sure you want to unlink this external account?')) return;
    const action = async (): Promise<void> => {
      try {
        await unlinkIdentity(identityId);
        setSuccessMsg('Account unlinked.');
        setErrorMsg(null);
        void queryClient.invalidateQueries({ queryKey: ['myIdentities'] });
      } catch (err) {
        if (!handleInterceptAal2(err, action)) {
          setErrorMsg(err instanceof Error ? err.message : 'Failed to unlink identity.');
        }
      }
    };
    await action();
  };

  const handleConnectOidc = async (cardSlug: string): Promise<void> => {
    const action = async (): Promise<void> => {
      try {
        const res = await startLinkIdentity(cardSlug);
        if (res.mode === 'redirect' && res.authorize_url) {
          window.location.href = res.authorize_url;
        }
      } catch (err) {
        if (!handleInterceptAal2(err, action)) {
          setErrorMsg(err instanceof Error ? err.message : 'Failed to initiate account linking.');
        }
      }
    };
    await action();
  };

  const handleLdapLinkSubmit = async (e: SyntheticEvent): Promise<void> => {
    e.preventDefault();
    if (!ldapModalCard) return;
    const targetCard = ldapModalCard;
    const user = ldapUsername;
    const pass = ldapPassword;

    const action = async (): Promise<void> => {
      try {
        setIsSubmittingLdap(true);
        setLdapErrorMsg(null);
        const startRes = await startLinkIdentity(targetCard.slug);
        if (!startRes.link_intent_id) {
          throw new Error('Missing link intent ID from server.');
        }
        await linkLdapIdentity(startRes.link_intent_id, user, pass);
        setLdapModalCard(null);
        setLdapUsername('');
        setLdapPassword('');
        setLdapErrorMsg(null);
        setSuccessMsg(`Account successfully linked (${targetCard.display_name}).`);
        setErrorMsg(null);
        ldapTriggerRef.current?.focus();
        void queryClient.invalidateQueries({ queryKey: ['myIdentities'] });
      } catch (err) {
        if (!handleInterceptAal2(err, action)) {
          const message = err instanceof Error ? err.message : 'Failed to link LDAP account.';
          setLdapErrorMsg(message);
        }
      } finally {
        setIsSubmittingLdap(false);
      }
    };
    await action();
  };

  const externalCards = (authCardsData?.cards ?? []).filter(
    (card) => card.provider_kind !== 'LOCAL_ADMIN',
  );
  const connectableCards = externalCards.filter(
    (card) => !identities?.some((id) => id.card_slug === card.slug),
  );

  if (isProfileLoading) {
    return (
      <div className="kb-personal-settings-container" data-testid="personal-settings-loading">
        <p>Loading personal settings...</p>
      </div>
    );
  }

  return (
    <div className="kb-personal-settings-container" data-testid="personal-settings-page">
      <header className="kb-personal-settings-header">
        <div className="kb-personal-settings-header-row">
          <div className="kb-personal-settings-header-content">
            <h1 className="kb-personal-settings-title">Personal Settings</h1>
            <p className="kb-personal-settings-subtitle">
              Manage your user profile, timezone, avatar, authentication credentials, and security keys.
            </p>
          </div>
          <div className="kb-personal-settings-header-actions">
            <StudioDocLink
              href="/docs/studio-configuration-reference#personal-settings"
              title="Personal Settings Documentation"
              testId="personal-settings-doc-link"
            />
          </div>
        </div>
      </header>

      <nav
        className="kb-personal-tabs"
        role="tablist"
        aria-label="Personal Settings Sections"
        onKeyDown={handleRovingTablistKeyDown}
      >
        <button
          type="button"
          role="tab"
          id="tab-profile"
          aria-controls="panel-profile"
          tabIndex={activeTab === 'profile' ? 0 : -1}
          aria-selected={activeTab === 'profile'}
          data-testid="tab-profile"
          className={`kb-personal-tab ${activeTab === 'profile' ? 'kb-personal-tab--active' : ''}`}
          onClick={() => {
            handleTabChange('profile');
          }}
        >
          Profile &amp; Security
        </button>
        <button
          type="button"
          role="tab"
          id="tab-achievements"
          aria-controls="panel-achievements"
          tabIndex={activeTab === 'achievements' ? 0 : -1}
          aria-selected={activeTab === 'achievements'}
          data-testid="tab-achievements"
          className={`kb-personal-tab ${activeTab === 'achievements' ? 'kb-personal-tab--active' : ''}`}
          onClick={() => {
            handleTabChange('achievements');
          }}
        >
          Trophy Yard
          {silentUnreadCount > 0 && (
            <span
              className="kb-trophy-silent-dot"
              data-testid="trophy-silent-dot"
              aria-label="New silent Meatloaf badges unlocked"
            />
          )}
        </button>
      </nav>

      {successMsg && (
        <div className="kb-personal-settings-alert kb-personal-settings-alert-success" role="alert" data-testid="alert-success">
          <span>{successMsg}</span>
          <button
            type="button"
            className="kb-personal-settings-btn kb-personal-settings-btn-secondary"
            onClick={() => { setSuccessMsg(null); }}
          >
            Dismiss
          </button>
        </div>
      )}

      {errorMsg && (
        <div className="kb-personal-settings-alert kb-personal-settings-alert-error" role="alert" data-testid="alert-error">
          <span>{errorMsg}</span>
          <button
            type="button"
            className="kb-personal-settings-btn kb-personal-settings-btn-secondary"
            onClick={() => { setErrorMsg(null); }}
          >
            Dismiss
          </button>
        </div>
      )}

      {activeTab === 'achievements' ? (
        <div role="tabpanel" id="panel-achievements" aria-labelledby="tab-achievements">
          <TrophyYardPanel highlightedSlug={highlightedSlug} />
        </div>
      ) : (
        <div role="tabpanel" id="panel-profile" aria-labelledby="tab-profile">
      {/* Section 1: Profile & Timezone */}
      <section className="kb-personal-settings-section" aria-labelledby="section-profile-title">
        <h2 id="section-profile-title" className="kb-personal-settings-section-title">
          Profile & Timezone
        </h2>
        <p className="kb-personal-settings-section-desc">
          Your display name, time zone for timestamps, and public profile picture.
        </p>

        <div className="kb-personal-settings-avatar-row">
          {profile?.avatar_url && hasValidAvatar ? (
            <button
              type="button"
              className="kb-personal-settings-avatar-preview kb-personal-settings-avatar-preview-clickable"
              aria-label="Zoom profile picture"
              data-testid="avatar-preview"
              onClick={() => { setIsLightboxOpen(true); }}
            >
              <UserAvatar
                size="2xl"
                avatarUrl={profile.avatar_url}
                displayName={profile.display_name}
                username={profile.username}
                email={profile.email}
                principalId={profile.id}
                onValidImageChange={handleAvatarValidChange}
              />
              <div className="kb-personal-settings-avatar-hover-zoom" aria-hidden="true">
                🔍
              </div>
            </button>
          ) : (
            <div className="kb-personal-settings-avatar-preview" data-testid="avatar-preview">
              <UserAvatar
                size="2xl"
                avatarUrl={profile?.avatar_url}
                displayName={profile?.display_name}
                username={profile?.username}
                email={profile?.email}
                principalId={profile?.id}
                onValidImageChange={handleAvatarValidChange}
              />
            </div>
          )}
          <div className="kb-personal-settings-avatar-actions">
            <input
              ref={fileInputRef}
              type="file"
              id="avatar-file-input"
              data-testid="avatar-file-input"
              accept="image/png,image/jpeg,image/webp"
              className="kb-personal-settings-file-hidden"
              onChange={handleAvatarFileChange}
            />
            <button
              type="button"
              className="kb-personal-settings-btn kb-personal-settings-btn-secondary"
              data-testid="upload-avatar-btn"
              onClick={() => { fileInputRef.current?.click(); }}
              disabled={uploadAvatarMutation.isPending}
            >
              Upload Picture
            </button>
            {profile?.avatar_url && hasValidAvatar && (
              <button
                type="button"
                className="kb-personal-settings-btn kb-personal-settings-btn-danger"
                data-testid="remove-avatar-btn"
                onClick={() => { deleteAvatarMutation.mutate(); }}
                disabled={deleteAvatarMutation.isPending}
              >
                Remove
              </button>
            )}
          </div>
        </div>

        <form onSubmit={handleProfileSubmit} className="kb-personal-settings-form">
          <div className="kb-personal-settings-field">
            <div className="kb-form-label-row">
              <label htmlFor="display-name" className="kb-personal-settings-label">
                Display Name
              </label>
              <FieldHelpHint
                title="Display Name"
                summary="Public name rendered on assigned cards, audit trails, and mentions."
                defaultValue="Defaults to account username"
                docHref="/docs/studio-configuration-reference#personal-settings-configuration-table"
                testId="personal-display-name-help"
                forControlId="display-name"
              />
            </div>
            <input
              id="display-name"
              data-testid="display-name-input"
              type="text"
              className="kb-personal-settings-input"
              value={currentDisplayName}
              onChange={(e) => { setDisplayNameInput(e.target.value); }}
              required
            />
          </div>

          <div className="kb-personal-settings-field">
            <div className="kb-form-label-row">
              <label htmlFor="timezone-select" className="kb-personal-settings-label">
                Timezone
              </label>
              <FieldHelpHint
                title="Timezone"
                summary="IANA timezone identifier governing all localized timestamps across the interface."
                defaultValue="UTC"
                validValues={['IANA Timezone database identifier']}
                docHref="/docs/studio-configuration-reference#workspace-studio"
                testId="personal-timezone-help"
                forControlId="timezone-select"
              />
            </div>
            <div className="kb-timezone-controls">
              <div className="kb-timezone-search-row">
                <input
                  type="text"
                  data-testid="timezone-filter-input"
                  className="kb-personal-settings-input kb-timezone-filter-input"
                  placeholder="Search timezones..."
                  value={timezoneFilter}
                  onChange={(e) => { setTimezoneFilter(e.target.value); }}
                />
                <button
                  type="button"
                  data-testid="timezone-auto-detect-btn"
                  className="kb-personal-settings-btn kb-personal-settings-btn-secondary kb-timezone-auto-btn"
                  onClick={handleAutoDetectTimezone}
                  title="Detect timezone from browser environment"
                >
                  Auto-detect
                </button>
              </div>
              <select
                id="timezone-select"
                data-testid="timezone-select"
                className="kb-personal-settings-select"
                value={currentTimezone}
                onChange={(e) => { setTimezoneInput(e.target.value); }}
              >
                {filteredTimezones.map((tz) => (
                  <option key={tz} value={tz}>
                    {tz}
                  </option>
                ))}
              </select>
            </div>
          </div>

          <div>
            <button
              type="submit"
              className="kb-personal-settings-btn kb-personal-settings-btn-primary"
              data-testid="save-profile-btn"
              disabled={updateProfileMutation.isPending}
            >
              Save Profile
            </button>
          </div>
        </form>
      </section>

      {/* Section 2: Password Change */}
      <section
        id="change-password"
        ref={changePasswordSectionRef}
        className={`kb-personal-settings-section${isOnboardingPassword ? ' kb-personal-settings-section--spotlight' : ''}`}
        aria-labelledby="section-password-title"
      >
        <h2 id="section-password-title" className="kb-personal-settings-section-title">
          Change Password
        </h2>
        <p className="kb-personal-settings-section-desc">
          Update your local authentication password. Requires min {profile?.is_server_admin ? 14 : 12} characters.
          Updating your password will revoke all other active sessions across devices.
        </p>

        {isOnboardingPassword && (
          <Callout
            variant="important"
            title="Step 1 of 2: Rotate Your Initial Admin Password"
            testId="onboarding-password-callout"
            className="kb-personal-settings-onboarding-callout"
          >
            <p>
              Take custody of your 👍kanban instance by setting a private password now. You can
              also replace your Authenticator App in Section 4 below without disabling 2FA first.
            </p>
          </Callout>
        )}

        {onboardingPasswordRotated && (
          <Callout
            variant="tip"
            title="Password Rotated"
            testId="onboarding-password-rotated-callout"
            className="kb-personal-settings-onboarding-callout"
            actions={
              <Link
                to="/settings/mcp?onboarding=token"
                className="kb-personal-settings-btn kb-personal-settings-btn-primary kb-onboarding-continue-link"
                data-testid="onboarding-continue-to-mcp-link"
              >
                Continue to Step 2: Mint MCP Key -&gt;
              </Link>
            }
          >
            <p>
              Your password is updated and prior sessions were revoked. Continue to Step 2 to mint
              your scoped MCP key.
            </p>
          </Callout>
        )}

        <form onSubmit={(e) => { void handlePasswordSubmit(e); }} className="kb-personal-settings-form">
          <div className="kb-personal-settings-field">
            <label htmlFor="current-password" className="kb-personal-settings-label">
              Current Password
            </label>
            <div className="kb-personal-settings-password-wrapper">
              <input
                ref={currentPasswordInputRef}
                id="current-password"
                data-testid="current-password-input"
                type={showCurrentPw ? 'text' : 'password'}
                className="kb-personal-settings-input kb-personal-settings-password-input"
                value={currentPassword}
                onChange={(e) => { setCurrentPassword(e.target.value); }}
                autoComplete="current-password"
                required
              />
              <button
                type="button"
                className="kb-personal-settings-toggle-pw"
                onClick={() => { setShowCurrentPw(!showCurrentPw); }}
                aria-label={showCurrentPw ? 'Hide password' : 'Show password'}
              >
                {showCurrentPw ? 'Hide' : 'Show'}
              </button>
            </div>
          </div>

          <div className="kb-personal-settings-field">
            <div className="kb-form-label-row">
              <label htmlFor="new-password" className="kb-personal-settings-label">
                New Password
              </label>
              <FieldHelpHint
                title="New Password"
                summary="Account password conforming to minimum entropy length requirements."
                defaultValue="Minimum 12 characters (14 for Server Admins)"
                validValues={['Minimum 12 characters (14 for Server Admins)']}
                docHref="/docs/multi-card-authentication-studio#password-security"
                testId="personal-new-password-help"
                forControlId="new-password"
              />
            </div>
            <div className="kb-personal-settings-password-wrapper">
              <input
                id="new-password"
                data-testid="new-password-input"
                type={showNewPw ? 'text' : 'password'}
                className="kb-personal-settings-input kb-personal-settings-password-input"
                value={newPassword}
                onChange={(e) => { setNewPassword(e.target.value); }}
                autoComplete="new-password"
                required
              />
              <button
                type="button"
                className="kb-personal-settings-toggle-pw"
                onClick={() => { setShowNewPw(!showNewPw); }}
                aria-label={showNewPw ? 'Hide password' : 'Show password'}
              >
                {showNewPw ? 'Hide' : 'Show'}
              </button>
            </div>
          </div>

          <div className="kb-personal-settings-field">
            <label htmlFor="confirm-password" className="kb-personal-settings-label">
              Confirm New Password
            </label>
            <input
              id="confirm-password"
              data-testid="confirm-password-input"
              type="password"
              className="kb-personal-settings-input"
              value={confirmPassword}
              onChange={(e) => { setConfirmPassword(e.target.value); }}
              autoComplete="new-password"
              required
            />
          </div>

          <div>
            <button
              type="submit"
              className="kb-personal-settings-btn kb-personal-settings-btn-primary"
              data-testid="change-password-btn"
            >
              Update Password
            </button>
          </div>
        </form>
      </section>

      {/* Section 3: Passkeys (WebAuthn) */}
      <section className="kb-personal-settings-section" aria-labelledby="section-passkeys-title">
        {(() => {
          const currentDomainRpId =
            mfaStatus?.current_rp_id ??
            passkeys?.[0]?.current_rp_id ??
            (typeof window !== 'undefined' && window.location.hostname
              ? window.location.hostname.toLowerCase()
              : '');
          return (
            <>
              <div className="kb-personal-settings-header-row">
                <div>
                  <h2 id="section-passkeys-title" className="kb-personal-settings-section-title">
                    Passkeys &amp; Security Keys
                  </h2>
                  <p className="kb-personal-settings-section-desc">
                    Fast, phishing-resistant authentication with WebAuthn / FIDO2 security keys or biometrics.
                  </p>
                  {currentDomainRpId ? (
                    <div className="kb-passkey-domain-header" data-testid="passkeys-current-domain-pill">
                      <span className="kb-passkey-domain-pill">
                        Current domain: <code>{currentDomainRpId}</code>
                      </span>
                      <FieldHelpHint
                        title="Domain-Bound Passkeys"
                        summary="WebAuthn passkeys are cryptographically bound to the Relying Party ID (rpId) of the domain where they were registered."
                        caution="Keys bound to another domain remain listed so you can rename or remove them, and must be tested on their registered domain."
                        docHref="/docs/multi-card-authentication-studio#webauthn-multi-origin-rp-id"
                        tabbable={true}
                        testId="passkeys-domain-help"
                      />
                    </div>
                  ) : null}
                </div>
          <div className="kb-personal-settings-header-actions">
            <div className="kb-passkey-action-card">
              <button
                type="button"
                className="kb-personal-settings-btn kb-personal-settings-btn-primary kb-personal-settings-btn--mr"
                data-testid="add-passkey-btn"
                disabled={!isSecure || !isSupported}
                onClick={() => {
                  setEnrollModal({ isOpen: true, initialAttachment: 'platform' });
                }}
              >
                + Add Passkey
              </button>
              <p className="kb-passkey-action-subtext" data-testid="passkey-helper-copy">
                Platform Passkeys sync across your device ecosystem (Touch ID, Windows Hello, iCloud Keychain, Google Password Manager).
              </p>
            </div>
            <div className="kb-passkey-action-card">
              <button
                type="button"
                className="kb-personal-settings-btn kb-personal-settings-btn-secondary"
                data-testid="add-fido2-key-btn"
                disabled={!isSecure || !isSupported}
                onClick={() => {
                  setEnrollModal({ isOpen: true, initialAttachment: 'cross-platform' });
                }}
              >
                + Add FIDO2 Security Key
              </button>
              <p className="kb-passkey-action-subtext" data-testid="security-key-helper-copy">
                Hardware Security Keys require a physical USB/NFC token (such as YubiKey or Titan Security Key).
              </p>
            </div>
          </div>
        </div>

        {!isSecure && (
          <Callout
            variant="warning"
            compact
            testId="webauthn-insecure-context-notice"
          >
            Browser WebAuthn requires HTTPS or localhost to register and use passkeys or security keys.
          </Callout>
        )}

        {passkeyVerifiedBanner && (
          <Callout
            variant="tip"
            compact
            testId="passkey-verified-banner"
            actions={
              <button
                type="button"
                className="kb-personal-settings-btn kb-personal-settings-btn-secondary"
                onClick={() => { setPasskeyVerifiedBanner(null); }}
              >
                Dismiss
              </button>
            }
          >
            <span>{passkeyVerifiedBanner}</span>
          </Callout>
        )}

        {passkeys && passkeys.length > 0 ? (
          <div className="kb-table-scroll-container">
            <table className="kb-personal-settings-table" data-testid="passkeys-table">
              <thead>
                <tr>
                  <th className="kb-personal-settings-th">Name</th>
                  <th className="kb-personal-settings-th">Created</th>
                  <th className="kb-personal-settings-th">Last Used</th>
                  <th className="kb-personal-settings-th kb-personal-settings-th-right">Actions</th>
                </tr>
              </thead>
              <tbody>
                {passkeys.map((pk) => {
                  const transports = (pk.transports ?? []).map((t) => t.toLowerCase());
                  const isFido2Key =
                    transports.some((t) => t === 'usb' || t === 'nfc' || t === 'ble') &&
                    !transports.some((t) => t === 'internal' || t === 'hybrid');
                  const badgeKind = isFido2Key ? 'security-key' : 'passkey';
                  const badgeLabel = isFido2Key ? '🔑 FIDO2 Security Key' : '📱 Passkey';
                  const currentDomainRpId =
                    pk.current_rp_id ??
                    mfaStatus?.current_rp_id ??
                    (typeof window !== 'undefined' && window.location.hostname
                      ? window.location.hostname.toLowerCase()
                      : '');
                  const keyRpId = (pk.rp_id ?? currentDomainRpId).trim().toLowerCase();
                  const isThisDomain =
                    pk.matches_current_domain ??
                    (!pk.rp_id || !currentDomainRpId || keyRpId === currentDomainRpId.toLowerCase());

                  return (
                    <tr key={pk.id} data-testid={`passkey-row-${pk.id}`}>
                      <td className="kb-personal-settings-td kb-personal-settings-td--title">
                        <div className="kb-passkey-cell-title">
                          <strong>
                            {pk.nickname && pk.nickname.length > 0 ? pk.nickname : 'Passkey'}
                          </strong>
                          <span
                            className={`kb-passkey-badge kb-passkey-badge--${badgeKind}`}
                            data-testid={`passkey-badge-${pk.id}`}
                          >
                            {badgeLabel}
                          </span>
                          {keyRpId ? (
                            <span
                              className={`kb-passkey-domain-badge ${
                                isThisDomain
                                  ? 'kb-passkey-domain-badge--this'
                                  : 'kb-passkey-domain-badge--other'
                              }`}
                              data-testid={`passkey-domain-badge-${pk.id}`}
                            >
                              {keyRpId} ({isThisDomain ? 'this domain' : 'other domain'})
                            </span>
                          ) : null}
                          {pk.suspect_clone_at && (
                            <span
                              className="kb-passkey-clone-warning"
                              data-testid={`passkey-clone-warning-${pk.id}`}
                              aria-label="Suspected cloned credential"
                              title={`Suspected clone recorded at ${pk.suspect_clone_at}`}
                            >
                              ⚠️ Suspected Clone
                            </span>
                          )}
                        </div>
                        <div className="kb-passkey-advanced-wrapper">
                          <AdvancedSection
                            title="Advanced Security Details"
                            summary="Raw AAGUID, Credential ID, sign count, transport flags, and session metadata"
                            testId={`passkey-advanced-${pk.id}`}
                            defaultOpen={false}
                          >
                            <div className="kb-passkey-advanced-grid" data-testid={`passkey-advanced-details-${pk.id}`}>
                              <div className="kb-passkey-adv-item">
                                <span className="kb-passkey-adv-label">Credential ID:</span>
                                <code data-testid={`passkey-cred-id-${pk.id}`}>{pk.credential_id ?? pk.id}</code>
                              </div>
                              <div className="kb-passkey-adv-item">
                                <span className="kb-passkey-adv-label">AAGUID:</span>
                                <code data-testid={`passkey-aaguid-${pk.id}`}>{pk.aaguid ?? '00000000-0000-0000-0000-000000000000'}</code>
                              </div>
                              <div className="kb-passkey-adv-item">
                                <span className="kb-passkey-adv-label">Sign Count:</span>
                                <span data-testid={`passkey-sign-count-${pk.id}`}>{pk.sign_count ?? 0}</span>
                              </div>
                              <div className="kb-passkey-adv-item">
                                <span className="kb-passkey-adv-label">Transport Flags:</span>
                                <span data-testid={`passkey-transports-${pk.id}`}>
                                  {transports.length > 0 ? transports.join(', ') : 'internal'}
                                </span>
                              </div>
                              <div className="kb-passkey-adv-item">
                                <span className="kb-passkey-adv-label">Session Metadata:</span>
                                <span data-testid={`passkey-session-metadata-${pk.id}`}>AAL2-Bound Passkey Token</span>
                              </div>
                            </div>
                          </AdvancedSection>
                        </div>
                      </td>
                      <td className="kb-personal-settings-td" data-label="Created">
                        {new Date(pk.created_at).toLocaleDateString()}
                      </td>
                      <td className="kb-personal-settings-td" data-label="Last Used">
                        {pk.last_used_at ? new Date(pk.last_used_at).toLocaleDateString() : 'Never'}
                      </td>
                      <td className="kb-personal-settings-td kb-personal-settings-td-right">
                        <div className="kb-passkey-actions">
                          <button
                            type="button"
                            className="kb-personal-settings-btn kb-personal-settings-btn-secondary"
                            data-testid={`test-passkey-${pk.id}`}
                            disabled={testingPasskeyId === pk.id || !isThisDomain}
                            aria-label={!isThisDomain && keyRpId ? `Test on ${keyRpId}` : undefined}
                            title={!isThisDomain && keyRpId ? `Test on ${keyRpId}` : undefined}
                            onClick={() => { void handleTestKey(pk); }}
                          >
                            {testingPasskeyId === pk.id ? 'Testing...' : 'Test Key'}
                          </button>
                          <button
                            type="button"
                            className="kb-personal-settings-btn kb-personal-settings-btn-secondary"
                            data-testid={`rename-passkey-${pk.id}`}
                            onClick={() => {
                              setEditingPasskey(pk);
                              setPasskeyNickname(pk.nickname ?? '');
                            }}
                          >
                            Rename
                          </button>
                          <button
                            type="button"
                            className="kb-personal-settings-btn kb-personal-settings-btn-danger"
                            data-testid={`delete-passkey-${pk.id}`}
                            onClick={() => { void handleDeletePasskey(pk.id); }}
                          >
                            Remove
                          </button>
                        </div>
                        {!isThisDomain && keyRpId ? (
                          <div
                            className="kb-passkey-cross-domain-hint"
                            data-testid={`passkey-test-hint-${pk.id}`}
                          >
                            Test on {keyRpId}
                          </div>
                        ) : null}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="kb-personal-settings-empty">
            No passkeys registered yet.
          </p>
        )}
            </>
          );
        })()}
      </section>

      {/* Section 4: Two-Factor Authentication & Recovery Codes */}
      <section className="kb-personal-settings-section" aria-labelledby="section-mfa-title">
        <h2 id="section-mfa-title" className="kb-personal-settings-section-title">
          Two-Factor Authentication (2FA)
        </h2>
        <p className="kb-personal-settings-section-desc">
          Protect your account with Passkeys as your primary 2FA method, backed by authenticator apps (TOTP) and emergency recovery codes.
        </p>

        <div className="kb-personal-settings-status-box">
          <div className="kb-personal-settings-stat-card">
            <div className="kb-personal-settings-stat-num" data-testid="mfa-status-passkeys">
              {passkeys && passkeys.length > 0 ? `${String(passkeys.length)} Enrolled` : 'Default 2FA'}
            </div>
            <div className="kb-personal-settings-stat-label">Passkeys (Primary 2FA)</div>
          </div>
          <div className="kb-personal-settings-stat-card">
            <div className="kb-personal-settings-stat-num" data-testid="mfa-status-totp">
              {mfaStatus?.totp_enabled ? 'Active' : 'Disabled'}
            </div>
            <div className="kb-personal-settings-stat-label">Authenticator App (Backup TOTP)</div>
          </div>
          <div className="kb-personal-settings-stat-card">
            <div className="kb-personal-settings-stat-num" data-testid="mfa-status-recovery-count">
              {mfaStatus?.recovery_codes_remaining ?? 0}
            </div>
            <div className="kb-personal-settings-stat-label">Remaining Recovery Codes</div>
          </div>
        </div>

        {(() => {
          const is2faActive = Boolean(mfaStatus?.totp_enabled) || Boolean(passkeys && passkeys.length > 0);
          return (
            <div className="kb-personal-settings-mfa-actions">
              {!mfaStatus?.totp_enabled ? (
                <button
                  type="button"
                  className="kb-personal-settings-btn kb-personal-settings-btn-primary"
                  data-testid="enable-totp-btn"
                  onClick={() => { void handleStartTotpEnroll(); }}
                >
                  Configure Authenticator App
                </button>
              ) : (
                <>
                  <button
                    type="button"
                    className="kb-personal-settings-btn kb-personal-settings-btn-secondary"
                    data-testid="replace-totp-btn"
                    onClick={() => { void handleStartTotpEnroll(); }}
                  >
                    Replace Authenticator App
                  </button>
                  <button
                    type="button"
                    className="kb-personal-settings-btn kb-personal-settings-btn-danger"
                    data-testid="disable-totp-btn"
                    onClick={() => { void handleDisableTotp(); }}
                  >
                    Disable Authenticator App
                  </button>
                </>
              )}

              <button
                type="button"
                className="kb-personal-settings-btn kb-personal-settings-btn-secondary"
                data-testid="regenerate-recovery-codes-btn"
                disabled={!is2faActive}
                title={!is2faActive ? 'Enable TOTP or Passkey 2FA first' : undefined}
                onClick={() => { void handleRegenerateRecoveryCodes(); }}
              >
                Regenerate Recovery Codes
              </button>
              {!is2faActive && (
                <span
                  className="kb-personal-settings-hint kb-personal-settings-hint-muted"
                  data-testid="regenerate-hint"
                >
                  Enable TOTP or Passkey 2FA first
                </span>
              )}
            </div>
          );
        })()}
      </section>

      {/* Section 5: Connected Accounts & External Identities */}
      <section className="kb-personal-settings-section" aria-labelledby="section-identities-title">
        <div className="kb-personal-settings-header-row">
          <div>
            <h2 id="section-identities-title" className="kb-personal-settings-section-title">
              Connected Accounts & External Identities
            </h2>
            <p className="kb-personal-settings-section-desc">
              Link external single sign-on identities (OIDC, OAuth2, LDAP) to your user profile. Unlinking requires fresh second-factor verification.
            </p>
          </div>
          <div className="kb-personal-settings-header-actions">
            {connectableCards.map((card) => (
              <button
                key={card.id || card.slug}
                type="button"
                className="kb-personal-settings-btn kb-personal-settings-btn-primary"
                data-testid={`connect-provider-${card.slug}`}
                onClick={(e) => {
                  if (card.provider_kind === 'LDAP') {
                    ldapTriggerRef.current = e.currentTarget;
                    setLdapModalCard(card);
                    setLdapErrorMsg(null);
                  } else {
                    void handleConnectOidc(card.slug);
                  }
                }}
              >
                + Connect {card.display_name}
              </button>
            ))}
          </div>
        </div>

        {externalCards.length === 0 && (
          <div className="kb-personal-settings-empty-providers" data-testid="no-external-providers-notice">
            <p className="kb-personal-settings-empty">
              No external identity providers (OIDC, OAuth2, LDAP) are currently enabled in this workspace.
            </p>
            {profile?.is_server_admin && (
              <p className="kb-personal-settings-admin-link">
                <a
                  href="/admin/auth"
                  className="kb-personal-settings-link"
                  data-testid="configure-providers-link"
                >
                  Configure Providers in Admin Auth Studio -&gt;
                </a>
              </p>
            )}
          </div>
        )}

        {identities && identities.length > 0 ? (
          <div className="kb-table-scroll-container">
            <table className="kb-personal-settings-table" data-testid="identities-table">
            <thead>
              <tr>
                <th className="kb-personal-settings-th">Provider</th>
                <th className="kb-personal-settings-th">Subject / Account</th>
                <th className="kb-personal-settings-th">Linked</th>
                <th className="kb-personal-settings-th kb-personal-settings-th-right">Actions</th>
              </tr>
            </thead>
            <tbody>
              {identities.map((ident) => (
                <tr key={ident.id} data-testid={`identity-row-${ident.id}`}>
                  <td className="kb-personal-settings-td" data-label="Provider">
                    <strong>{ident.card_slug}</strong> ({(ident.provider_kind ?? ident.provider_type ?? '').toUpperCase()})
                  </td>
                  <td className="kb-personal-settings-td" data-label="Subject / Account">
                    {ident.subject_email_at_link ?? ident.immutable_subject_id ?? ident.card_display_name ?? ident.display_name ?? ident.email ?? ident.subject_id ?? 'Unknown'}
                  </td>
                  <td className="kb-personal-settings-td" data-label="Linked">
                    {ident.created_at ? new Date(ident.created_at).toLocaleDateString() : 'N/A'}
                  </td>
                  <td className="kb-personal-settings-td kb-personal-settings-td-right" data-label="Actions">
                    <button
                      type="button"
                      className="kb-personal-settings-btn kb-personal-settings-btn-danger"
                      data-testid={`unlink-identity-${ident.id}`}
                      onClick={() => { void handleUnlinkIdentity(ident.id); }}
                    >
                      Unlink
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        ) : (
          <p className="kb-personal-settings-empty">
            No external identities linked.
          </p>
        )}
      </section>

      {/* Section 5: Agent Onboarding Prompt Card */}
      <AgentOnboardingPromptCard />
        </div>
      )}

      <footer className="kb-personal-settings-footer">
        <Link
          to="/about"
          className="kb-personal-settings-about-link"
          data-testid="personal-settings-about-link"
        >
          ℹ️ About 👍kanban
        </Link>
      </footer>

      {/* TOTP Setup Modal */}
      {totpSetupStep && (
        <div className="kb-personal-settings-modal-backdrop" role="presentation">
          <div
            className="kb-personal-settings-modal"
            role="dialog"
            aria-modal="true"
            aria-labelledby="totp-modal-title"
          >
            <div className="kb-personal-settings-modal-header">
              <h3 id="totp-modal-title" className="kb-personal-settings-modal-title">
                Configure Authenticator App
              </h3>
              <button
                type="button"
                className="kb-personal-settings-btn kb-personal-settings-btn-secondary"
                onClick={() => { setTotpSetupStep(null); }}
              >
                Cancel
              </button>
            </div>
            <form onSubmit={(e) => { void handleConfirmTotp(e); }}>
              <div className="kb-personal-settings-modal-body">
                <p className="kb-personal-settings-modal-text">
                  Scan the QR code or enter the secret code into your authenticator app (Google
                  Authenticator, 1Password, Bitwarden, etc.):
                </p>
                {totpSetupStep.secret && (
                  <div
                    className="kb-personal-settings-secret-box"
                    data-testid="totp-secret-key"
                  >
                    {totpSetupStep.secret}
                  </div>
                )}
                <div className="kb-personal-settings-field">
                  <label htmlFor="totp-verify-code" className="kb-personal-settings-label">
                    Enter 6-digit Verification Code
                  </label>
                  <input
                    id="totp-verify-code"
                    data-testid="totp-verification-input"
                    type="text"
                    maxLength={6}
                    className="kb-personal-settings-input"
                    value={totpVerificationCode}
                    onChange={(e) => { setTotpVerificationCode(e.target.value); }}
                    placeholder="123456"
                    required
                  />
                </div>
              </div>
              <div className="kb-personal-settings-modal-footer">
                <button
                  type="button"
                  className="kb-personal-settings-btn kb-personal-settings-btn-secondary"
                  onClick={() => { setTotpSetupStep(null); }}
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  className="kb-personal-settings-btn kb-personal-settings-btn-primary"
                  data-testid="confirm-totp-btn"
                >
                  Verify & Activate
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* Recovery Codes Modal */}
      {recoveryModalCodes && (
        <div className="kb-personal-settings-modal-backdrop" role="presentation">
          <div
            className="kb-personal-settings-modal"
            role="dialog"
            aria-modal="true"
            aria-labelledby="recovery-modal-title"
          >
            <div className="kb-personal-settings-modal-header">
              <h3 id="recovery-modal-title" className="kb-personal-settings-modal-title">
                One-Time Recovery Codes
              </h3>
            </div>
            <div className="kb-personal-settings-modal-body">
              <p className="kb-personal-settings-modal-text">
                Store these recovery codes in a secure location. Each code can only be used once to access
                your account if you lose your 2FA device.
              </p>
              <div className="kb-personal-settings-recovery-grid" data-testid="recovery-codes-grid">
                {recoveryModalCodes.map((code, idx) => (
                  <div key={idx} className="kb-personal-settings-recovery-item">
                    {code}
                  </div>
                ))}
              </div>
            </div>
            <div className="kb-personal-settings-modal-footer">
              <button
                type="button"
                className="kb-personal-settings-btn kb-personal-settings-btn-secondary"
                data-testid="copy-recovery-codes-btn"
                onClick={() => {
                  void (async () => {
                    const codesText = recoveryModalCodes.join('\n');
                    const ok = await copyToClipboard(codesText);
                    if (ok) {
                      setRecoveryCodesCopied(true);
                      setTimeout(() => {
                        setRecoveryCodesCopied(false);
                      }, 2000);
                    }
                  })();
                }}
              >
                {recoveryCodesCopied ? 'Copied!' : 'Copy Codes'}
              </button>
              <button
                type="button"
                className="kb-personal-settings-btn kb-personal-settings-btn-primary"
                data-testid="close-recovery-modal-btn"
                onClick={() => { setRecoveryModalCodes(null); }}
              >
                I Have Saved These Codes
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Rename Passkey Modal */}
      {editingPasskey && (
        <div className="kb-personal-settings-modal-backdrop" role="presentation">
          <div
            className="kb-personal-settings-modal"
            role="dialog"
            aria-modal="true"
            aria-labelledby="rename-passkey-title"
          >
            <div className="kb-personal-settings-modal-header">
              <h3 id="rename-passkey-title" className="kb-personal-settings-modal-title">
                Rename Passkey
              </h3>
              <button
                type="button"
                className="kb-personal-settings-btn kb-personal-settings-btn-secondary"
                onClick={() => { setEditingPasskey(null); }}
              >
                Cancel
              </button>
            </div>
            <form onSubmit={(e) => { void handleRenamePasskey(e); }}>
              <div className="kb-personal-settings-modal-body">
                <div className="kb-personal-settings-field">
                  <label htmlFor="passkey-nickname" className="kb-personal-settings-label">
                    Passkey Label / Nickname
                  </label>
                  <input
                    id="passkey-nickname"
                    data-testid="passkey-nickname-input"
                    type="text"
                    className="kb-personal-settings-input"
                    value={passkeyNickname}
                    onChange={(e) => { setPasskeyNickname(e.target.value); }}
                    required
                  />
                </div>
              </div>
              <div className="kb-personal-settings-modal-footer">
                <button
                  type="button"
                  className="kb-personal-settings-btn kb-personal-settings-btn-secondary"
                  onClick={() => { setEditingPasskey(null); }}
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  className="kb-personal-settings-btn kb-personal-settings-btn-primary"
                  data-testid="save-passkey-nickname-btn"
                >
                  Save
                </button>
              </div>
            </form>
          </div>
        </div>
      )}



      {/* Passkey / FIDO2 Security Key Enrollment Modal */}
      <PasskeyEnrollModal
        key={`${enrollModal.initialAttachment}-${String(enrollModal.isOpen)}`}
        isOpen={enrollModal.isOpen}
        initialAttachment={enrollModal.initialAttachment}
        onClose={() => {
          setEnrollModal((prev) => ({ ...prev, isOpen: false }));
        }}
        onSuccess={(msg) => {
          setSuccessMsg(msg);
          setErrorMsg(null);
        }}
        onInterceptAal2={handleInterceptAal2}
      />

      {/* LDAP Credentials Modal */}
      {ldapModalCard && (
        <div className="kb-personal-settings-modal-backdrop" role="presentation">
          <div
            className="kb-personal-settings-modal"
            role="dialog"
            aria-modal="true"
            aria-labelledby="ldap-modal-title"
            data-testid="ldap-credentials-modal"
          >
            <div className="kb-personal-settings-modal-header">
              <h3 id="ldap-modal-title" className="kb-personal-settings-modal-title">
                Connect {ldapModalCard.display_name}
              </h3>
              <button
                type="button"
                className="kb-personal-settings-modal-close-btn"
                aria-label="Close LDAP modal"
                disabled={isSubmittingLdap}
                onClick={closeLdapModal}
              >
                ✕
              </button>
            </div>
            <form onSubmit={(e) => { void handleLdapLinkSubmit(e); }}>
              <div className="kb-personal-settings-modal-body">
                {ldapErrorMsg && (
                  <div
                    role="alert"
                    className="kb-personal-settings-alert kb-personal-settings-alert-error"
                    data-testid="ldap-modal-error"
                  >
                    <span>{ldapErrorMsg}</span>
                  </div>
                )}
                <p className="kb-personal-settings-modal-text">
                  Enter your directory credentials for {ldapModalCard.display_name} to link your account.
                </p>
                <div className="kb-personal-settings-field">
                  <label htmlFor="ldap-link-username" className="kb-personal-settings-label">
                    Username
                  </label>
                  <input
                    ref={ldapUsernameInputRef}
                    id="ldap-link-username"
                    data-testid="ldap-link-username-input"
                    type="text"
                    className="kb-personal-settings-input"
                    value={ldapUsername}
                    onChange={(e) => { setLdapUsername(e.target.value); }}
                    autoComplete="username"
                    required
                  />
                </div>
                <div className="kb-personal-settings-field">
                  <label htmlFor="ldap-link-password" className="kb-personal-settings-label">
                    Password
                  </label>
                  <input
                    id="ldap-link-password"
                    data-testid="ldap-link-password-input"
                    type="password"
                    className="kb-personal-settings-input"
                    value={ldapPassword}
                    onChange={(e) => { setLdapPassword(e.target.value); }}
                    autoComplete="current-password"
                    required
                  />
                </div>
              </div>
              <div className="kb-personal-settings-modal-footer">
                <button
                  type="button"
                  className="kb-personal-settings-btn kb-personal-settings-btn-secondary"
                  disabled={isSubmittingLdap}
                  onClick={closeLdapModal}
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  className="kb-personal-settings-btn kb-personal-settings-btn-primary"
                  data-testid="submit-ldap-link-btn"
                  disabled={isSubmittingLdap}
                >
                  {isSubmittingLdap ? 'Connecting...' : 'Connect'}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {cropFile && (
        <AvatarCropModal
          file={cropFile}
          onSave={(blob) => {
            uploadAvatarMutation.mutate(blob);
            setCropFile(null);
          }}
          onClose={() => { setCropFile(null); }}
          isSaving={uploadAvatarMutation.isPending}
        />
      )}

      {isLightboxOpen && profile?.avatar_url && hasValidAvatar && (
        <AvatarLightboxModal
          avatarUrl={profile.avatar_url}
          displayName={profile.display_name}
          onClose={() => { setIsLightboxOpen(false); }}
        />
      )}
    </div>
  );
}
