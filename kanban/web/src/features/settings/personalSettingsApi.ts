// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import { apiFetch } from '../../api/client';
import type {
  PublicKeyCredentialCreationOptionsJSON,
  PublicKeyCredentialRequestOptionsJSON,
  SerializedRegistrationCredential,
  SerializedAssertionCredential,
} from '../auth/webauthn';

export type {
  PublicKeyCredentialCreationOptionsJSON,
  PublicKeyCredentialRequestOptionsJSON,
  SerializedRegistrationCredential,
  SerializedAssertionCredential,
};

export interface UserProfileResponse {
  id?: string;
  principal_id: string;
  workspace_id?: string;
  display_name: string;
  username: string;
  handle?: string;
  email: string | null;
  timezone: string;
  avatar_url: string | null;
  roles?: string[];
  is_server_admin: boolean;
  is_workspace_admin?: boolean;
  is_project_admin?: boolean;
  workspace_role?: string;
  workspace_capabilities?: string[];
  workspace_permissions?: string[];
  has_local_password?: boolean;
  aal_level?: number;
  mfa_pending?: boolean;
}

export interface UpdateProfileRequest {
  display_name?: string;
  timezone?: string;
}

export interface ChangePasswordRequest {
  current_password: string;
  new_password: string;
}

export interface WebauthnCredentialItem {
  id: string;
  credential_id?: string | null;
  nickname?: string | null;
  rp_id?: string | null;
  current_rp_id?: string | null;
  matches_current_domain?: boolean;
  created_at: string;
  last_used_at: string | null;
  aaguid: string | null;
  transports?: string[] | null;
  sign_count?: number;
  suspect_clone_at?: string | null;
}

export interface MfaStatusResponse {
  totp_enabled: boolean;
  passkeys_count: number;
  domain_passkeys_count?: number;
  current_rp_id?: string | null;
  recovery_codes_remaining: number;
  preferred_method?: 'webauthn' | 'totp' | 'recovery';
}

export interface TotpEnrollResponse {
  secret?: string;
  otpauth_url?: string;
  provisioning_uri?: string;
  recovery_codes?: string[];
  challenge_id?: string;
}

export interface RecoveryCodesResponse {
  recovery_codes: string[];
}

export async function fetchMyProfile(): Promise<UserProfileResponse> {
  return (await apiFetch('GET', '/api/v1/auth/me' as never)) as UserProfileResponse;
}

export async function updateMyProfile(
  payload: UpdateProfileRequest,
): Promise<UserProfileResponse> {
  return (await apiFetch('PATCH', '/api/v1/auth/me' as never, {
    body: JSON.stringify(payload),
    headers: { 'Content-Type': 'application/json' },
  })) as UserProfileResponse;
}

export async function uploadAvatar(file: File | Blob): Promise<UserProfileResponse> {
  const formData = new FormData();
  formData.append('file', file);
  return (await apiFetch('PUT', '/api/v1/auth/me/avatar' as never, {
    body: formData,
  })) as UserProfileResponse;
}

export async function deleteAvatar(): Promise<UserProfileResponse> {
  return (await apiFetch('DELETE', '/api/v1/auth/me/avatar' as never)) as UserProfileResponse;
}

export async function changePassword(
  payload: ChangePasswordRequest,
): Promise<{ ok: boolean; message: string }> {
  return (await apiFetch('POST', '/api/v1/auth/me/password' as never, {
    body: JSON.stringify(payload),
    headers: { 'Content-Type': 'application/json' },
  })) as { ok: boolean; message: string };
}

export async function fetchMfaStatus(): Promise<MfaStatusResponse> {
  return (await apiFetch('GET', '/api/v1/auth/mfa/status' as never)) as MfaStatusResponse;
}

export async function fetchPasskeys(): Promise<WebauthnCredentialItem[]> {
  const res = (await apiFetch('GET', '/api/v1/auth/webauthn/credentials' as never)) as
    | WebauthnCredentialItem[]
    | { credentials: WebauthnCredentialItem[] };
  return Array.isArray(res) ? res : res.credentials;
}

export async function renamePasskey(
  credentialId: string,
  nickname: string,
): Promise<WebauthnCredentialItem> {
  return (await apiFetch(
    'PATCH',
    '/api/v1/auth/webauthn/credentials/{credential_id}' as never,
    {
      params: { credential_id: credentialId },
      body: JSON.stringify({ nickname }),
      headers: { 'Content-Type': 'application/json' },
    },
  )) as WebauthnCredentialItem;
}

export async function deletePasskey(credentialId: string): Promise<void> {
  await apiFetch('DELETE', '/api/v1/auth/webauthn/credentials/{credential_id}' as never, {
    params: { credential_id: credentialId },
  });
}

export async function fetchWebauthnRegistrationOptions(
  attachment?: 'platform' | 'cross-platform',
): Promise<PublicKeyCredentialCreationOptionsJSON> {
  const body = attachment ? { authenticator_attachment: attachment } : {};
  return (await apiFetch('POST', '/api/v1/auth/webauthn/register/options' as never, {
    body: JSON.stringify(body),
    headers: { 'Content-Type': 'application/json' },
  })) as PublicKeyCredentialCreationOptionsJSON;
}

export async function verifyWebauthnRegistration(payload: {
  nickname?: string;
  credential: SerializedRegistrationCredential;
}): Promise<{ verified: boolean; credential_id: string; nickname?: string }> {
  return (await apiFetch('POST', '/api/v1/auth/webauthn/register/verify' as never, {
    body: JSON.stringify(payload),
    headers: { 'Content-Type': 'application/json' },
  })) as { verified: boolean; credential_id: string; nickname?: string };
}

export async function fetchWebauthnAuthenticationOptions(): Promise<PublicKeyCredentialRequestOptionsJSON> {
  return (await apiFetch('POST', '/api/v1/auth/webauthn/authenticate/options' as never, {
    body: JSON.stringify({}),
    headers: { 'Content-Type': 'application/json' },
  })) as PublicKeyCredentialRequestOptionsJSON;
}

export async function verifyWebauthnAuthentication(payload: {
  credential: SerializedAssertionCredential;
}): Promise<{ verified: boolean; credential_id?: string; aal_level?: number }> {
  return (await apiFetch('POST', '/api/v1/auth/webauthn/authenticate/verify' as never, {
    body: JSON.stringify(payload),
    headers: { 'Content-Type': 'application/json' },
  })) as { verified: boolean; credential_id?: string; aal_level?: number };
}

export async function enrollTotp(): Promise<TotpEnrollResponse> {
  return (await apiFetch('POST', '/api/v1/auth/mfa/totp/enroll' as never)) as TotpEnrollResponse;
}

export async function confirmTotp(
  code: string,
): Promise<{ ok: boolean; recovery_codes: string[] }> {
  return (await apiFetch('POST', '/api/v1/auth/mfa/totp/confirm' as never, {
    body: JSON.stringify({ code }),
    headers: { 'Content-Type': 'application/json' },
  })) as { ok: boolean; recovery_codes: string[] };
}

export async function deleteTotp(): Promise<void> {
  await apiFetch('DELETE', '/api/v1/auth/mfa/totp' as never);
}

export async function regenerateRecoveryCodes(): Promise<RecoveryCodesResponse> {
  return (await apiFetch(
    'POST',
    '/api/v1/auth/mfa/recovery/regenerate' as never,
  )) as RecoveryCodesResponse;
}

export interface ExternalIdentityItem {
  id: string;
  card_slug: string;
  card_display_name?: string | null;
  provider_kind?: string;
  subject_email_at_link?: string | null;
  immutable_subject_id?: string | null;
  created_at: string;
  last_login_at?: string | null;
  // Backward-compatibility optional fields
  provider_type?: string;
  subject_id?: string;
  email?: string | null;
  display_name?: string | null;
  last_used_at?: string | null;
}

export interface ExternalIdentitiesResponse {
  identities: ExternalIdentityItem[];
}

export async function fetchExternalIdentities(): Promise<ExternalIdentityItem[]> {
  try {
    const res = (await apiFetch('GET', '/api/v1/auth/identities' as never)) as ExternalIdentitiesResponse | undefined;
    return res?.identities ?? [];
  } catch {
    return [];
  }
}

export async function startLinkIdentity(
  cardSlug: string,
): Promise<{ mode: string; authorize_url?: string; link_intent_id?: string }> {
  return (await apiFetch('POST', '/api/v1/auth/identities/link/start' as never, {
    body: JSON.stringify({ card_slug: cardSlug }),
    headers: { 'Content-Type': 'application/json' },
  })) as { mode: string; authorize_url?: string; link_intent_id?: string };
}

export async function linkLdapIdentity(
  linkIntentId: string,
  username: string,
  password: string,
): Promise<{ linked: boolean }> {
  return (await apiFetch('POST', '/api/v1/auth/identities/link/ldap' as never, {
    body: JSON.stringify({ link_intent_id: linkIntentId, username, password }),
    headers: { 'Content-Type': 'application/json' },
  })) as { linked: boolean };
}

export async function unlinkIdentity(identityId: string): Promise<void> {
  await apiFetch('DELETE', '/api/v1/auth/identities/{identity_id}' as never, {
    params: { identity_id: identityId },
  });
}

export type OnboardingLevel =
  | 'level_1_manual'
  | 'level_2_exec'
  | 'level_3_plan_exec'
  | 'level_4_factory';

export type PlanningSubagentsMode = 'none' | 'single' | 'multi';
export type ExecutionTopology = 'single_thread' | 'teamwork' | 'swarm';
export type PersistenceScope = 'local_only' | 'global_allowed';

export interface AgentOnboardingPrefs {
  scope: PersistenceScope;
  execution_mode: ExecutionTopology;
  model_strategy: 'quota_sipping_flash' | 'hybrid' | 'unconstrained_max';
  qa_rigor: 'standard' | 'strict_forensic';
  custom_notes: string;
  level?: OnboardingLevel | null;
  install_ticket_skill?: boolean | null;
  install_manager_skill?: boolean | null;
  planning_subagents?: PlanningSubagentsMode | null;
  enable_closing_gates?: boolean | null;
  execution_topology?: ExecutionTopology | null;
  persistence_scope?: PersistenceScope | null;
}

export interface UserPreferencesResponse {
  principal_id: string;
  workspace_id: string;
  agent_onboarding_prefs: AgentOnboardingPrefs;
}

export interface UpdateUserPreferencesRequest {
  agent_onboarding_prefs?: Partial<AgentOnboardingPrefs>;
  scope?: PersistenceScope;
  execution_mode?: ExecutionTopology;
  model_strategy?: 'quota_sipping_flash' | 'hybrid' | 'unconstrained_max';
  qa_rigor?: 'standard' | 'strict_forensic';
  custom_notes?: string;
  level?: OnboardingLevel | null;
  install_ticket_skill?: boolean | null;
  install_manager_skill?: boolean | null;
  planning_subagents?: PlanningSubagentsMode | null;
  enable_closing_gates?: boolean | null;
  execution_topology?: ExecutionTopology | null;
  persistence_scope?: PersistenceScope | null;
}

export async function fetchUserPreferences(): Promise<UserPreferencesResponse> {
  const result = (await apiFetch('GET', '/api/v1/users/me/preferences' as never)) as
    | UserPreferencesResponse
    | null
    | undefined;
  return (
    result ?? {
      principal_id: '',
      workspace_id: '',
      agent_onboarding_prefs: {
        scope: 'local_only',
        execution_mode: 'swarm',
        model_strategy: 'quota_sipping_flash',
        qa_rigor: 'strict_forensic',
        custom_notes: '',
      },
    }
  );
}

export async function updateUserPreferences(
  payload: UpdateUserPreferencesRequest,
): Promise<UserPreferencesResponse> {
  return (await apiFetch('PATCH', '/api/v1/users/me/preferences' as never, {
    body: JSON.stringify(payload),
    headers: { 'Content-Type': 'application/json' },
  })) as UserPreferencesResponse;
}
