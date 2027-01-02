import React, { useCallback, useEffect, useState, useRef, type JSX } from 'react';
import {
  getMaskedSecretDisplayValue,
  resolveNextSecretValue,
  supportsWebkitTextSecurity,
} from '../../components/security/maskedSecret';
import { EmojiHint } from '../../components/emoji/EmojiHint';
import { AdvancedSection } from '../../ui/AdvancedSection';
import { StudioDocLink } from '../../components/help/StudioDocLink';
import { FieldHelpHint } from '../../components/help/FieldHelpHint';
import { useAal2DirtyKeepalive } from '../../components/help/WebSudoModalHost';
import { useFocusTrap } from '../drawer/useFocusTrap';
import { isAal2StepUpCancelled } from '../../api/client';
import {
  isTopLevelOverlayOpen,
  useBackdropDismiss,
} from '../../hooks/useBackdropDismiss';
import {
  Google,
  GitHub,
  ActiveDirectory,
  Ldap,
  Key,
  renderAuthIcon,
} from '../../components/icons/KanbanIcons';
import type {
  AdminAuthCard,
  CreateAuthCardPayload,
  UpdateAuthCardPayload,
  ProviderKind,
  GoogleOAuthJsonPreviewResponse,
  TestHandshakeResult,
} from './adminAuthApi';
import { testAuthCardHandshake, testDraftAuthCardHandshake } from './adminAuthApi';
import './adminAuth.css';

export interface AuthCardEditorDrawerProps {
  isOpen: boolean;
  card: AdminAuthCard | null; // null = create new card
  onClose: () => void;
  onSave: (
    payload: CreateAuthCardPayload | UpdateAuthCardPayload,
    isEdit: boolean,
  ) => Promise<void>;
  onTestHandshake?: (
    card: AdminAuthCard | null,
    payload: CreateAuthCardPayload,
  ) => Promise<TestHandshakeResult>;
}

export type ProviderPreset =
  | 'google'
  | 'github'
  | 'active-directory'
  | 'openldap'
  | 'custom-oauth';

const SLUG_REGEX = /^[a-z0-9][a-z0-9-]{1,46}[a-z0-9]$/;
const SPKI_REGEX = /^[A-Fa-f0-9]{64}$/;

export function AuthCardEditorDrawer({
  isOpen,
  card,
  onClose,
  onSave,
  onTestHandshake,
}: AuthCardEditorDrawerProps): JSX.Element | null {
  const isEdit = Boolean(card);
  const drawerRef = useRef<HTMLDivElement | null>(null);

  // Active preset
  const [activePreset, setActivePreset] = useState<ProviderPreset | null>(null);

  // Handshake test state
  const [isTestingHandshake, setIsTestingHandshake] = useState(false);
  const [handshakeResult, setHandshakeResult] = useState<{ status: 'healthy' | 'failed' | 'unverified'; message: string } | null>(null);

  // Common metadata
  const [prevCard, setPrevCard] = useState<AdminAuthCard | null>(card);
  const [providerKind, setProviderKind] = useState<ProviderKind>(() => card?.provider_kind ?? 'OIDC');
  const [slug, setSlug] = useState(() => card?.slug ?? '');
  const [slugCustomized, setSlugCustomized] = useState(false);
  const [displayName, setDisplayName] = useState(() => card?.display_name ?? '');
  const [buttonSubtext, setButtonSubtext] = useState(() => card?.button_subtext ?? '');
  const [iconPreset, setIconPreset] = useState(() => card?.icon_preset ?? 'shield');
  const [isEnabled, setIsEnabled] = useState(() => card?.is_enabled ?? true);
  const [autoProvisionUsers, setAutoProvisionUsers] = useState(() => card?.auto_provision_users ?? true);
  const [allowedEmailDomains, setAllowedEmailDomains] = useState(() => card?.allowed_email_domains.join(', ') ?? '');

  // Access policies
  const [accessPolicyMode, setAccessPolicyMode] = useState<'any_user' | 'restricted'>(() => {
    const pub = card?.public_config;
    if (pub?.access_mode === 'group_restricted') return 'restricted';
    if (Array.isArray(pub?.admin_allowlist) && pub.admin_allowlist.length > 0) return 'restricted';
    if (Array.isArray(pub?.user_allowlist) && pub.user_allowlist.length > 0) return 'restricted';
    return 'any_user';
  });
  const [adminAllowlist, setAdminAllowlist] = useState(() => {
    const list = card?.public_config.admin_allowlist;
    return Array.isArray(list) ? list.join(', ') : '';
  });
  const [userAllowlist, setUserAllowlist] = useState(() => {
    const list = card?.public_config.user_allowlist;
    return Array.isArray(list) ? list.join(', ') : '';
  });
  const [adminGroups, setAdminGroups] = useState(() => {
    const list = card?.public_config.admin_groups;
    return Array.isArray(list) ? list.join(', ') : '';
  });
  const [userGroups, setUserGroups] = useState(() => {
    const list = card?.public_config.user_groups;
    return Array.isArray(list) ? list.join(', ') : '';
  });

  // OIDC / OAuth2 fields
  const [issuerUrl, setIssuerUrl] = useState(() => (typeof card?.public_config.issuer === 'string' ? card.public_config.issuer : (typeof card?.public_config.issuer_url === 'string' ? card.public_config.issuer_url : '')));
  const [clientId, setClientId] = useState(() => (typeof card?.public_config.client_id === 'string' ? card.public_config.client_id : ''));
  const [authorizationEndpoint, setAuthorizationEndpoint] = useState(() => (typeof card?.public_config.authorization_endpoint === 'string' ? card.public_config.authorization_endpoint : ''));
  const [tokenEndpoint, setTokenEndpoint] = useState(() => (typeof card?.public_config.token_endpoint === 'string' ? card.public_config.token_endpoint : ''));
  const [userinfoEndpoint, setUserinfoEndpoint] = useState(() => (typeof card?.public_config.userinfo_endpoint === 'string' ? card.public_config.userinfo_endpoint : ''));
  const [scopes, setScopes] = useState(() => {
    const sc = card?.public_config.scopes;
    if (Array.isArray(sc)) return sc.join(', ');
    if (typeof sc === 'string') return sc;
    return 'openid, profile, email';
  });
  const [tokenAuthMethod, setTokenAuthMethod] = useState<'client_secret_basic' | 'private_key_jwt'>(() =>
    card?.public_config.client_auth === 'private_key_jwt' || card?.public_config.token_auth_method === 'private_key_jwt'
      ? 'private_key_jwt'
      : 'client_secret_basic',
  );

  // LDAP fields
  const [serverUrl, setServerUrl] = useState(() => (typeof card?.public_config.url === 'string' ? card.public_config.url : (typeof card?.public_config.server_url === 'string' ? card.public_config.server_url : '')));
  const [startTls, setStartTls] = useState(() => Boolean(card?.public_config.transport_mode === 'starttls' || card?.public_config.start_tls));
  const [bindDn, setBindDn] = useState(() => (typeof card?.public_config.service_bind_dn === 'string' ? card.public_config.service_bind_dn : (typeof card?.public_config.bind_dn === 'string' ? card.public_config.bind_dn : '')));
  const [baseDn, setBaseDn] = useState(() => (typeof card?.public_config.base_dn === 'string' ? card.public_config.base_dn : ''));
  const [userFilter, setUserFilter] = useState(() =>
    typeof card?.public_config.user_search_filter === 'string'
      ? card.public_config.user_search_filter
      : (typeof card?.public_config.user_filter === 'string' ? card.public_config.user_filter : '(sAMAccountName={username})'),
  );
  const [subjectAttribute, setSubjectAttribute] = useState(() =>
    typeof card?.public_config.subject_attribute === 'string' ? card.public_config.subject_attribute : 'objectGUID',
  );
  const [emailAttribute, setEmailAttribute] = useState(() =>
    typeof card?.public_config.email_attribute === 'string' ? card.public_config.email_attribute : 'mail',
  );
  const [displayNameAttribute, setDisplayNameAttribute] = useState(() =>
    typeof card?.public_config.display_name_attribute === 'string' ? card.public_config.display_name_attribute : 'displayName',
  );
  const [caPem, setCaPem] = useState(() => (typeof card?.public_config.ca_cert_pem === 'string' ? card.public_config.ca_cert_pem : (typeof card?.public_config.ca_pem === 'string' ? card.public_config.ca_pem : '')));
  const [spkiPin, setSpkiPin] = useState(() => {
    const pins = card?.public_config.spki_sha256_pins;
    if (Array.isArray(pins) && pins.length > 0) return pins[0] as string;
    return typeof card?.public_config.spki_sha256_pin === 'string' ? card.public_config.spki_sha256_pin : '';
  });


  // Google OAuth JSON Importer state (KB-AUTH-JSON)
  const [googleJsonPasteOpen, setGoogleJsonPasteOpen] = useState(false);
  const [googleJsonPasteText, setGoogleJsonPasteText] = useState('');
  const [googleJsonError, setGoogleJsonError] = useState<string | null>(null);
  const [googleJsonPreview, setGoogleJsonPreview] = useState<GoogleOAuthJsonPreviewResponse | null>(null);
  const [isDraggingOver, setIsDraggingOver] = useState(false);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  // Secret input and write-only state
  const [secretInput, setSecretInput] = useState('');
  const [replaceSecret, setReplaceSecret] = useState(() => !card);
  const [copiedCallback, setCopiedCallback] = useState(false);
  const [prevIsOpen, setPrevIsOpen] = useState(isOpen);
  const isWebkitMasked = supportsWebkitTextSecurity();

  // Submission & Validation errors
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});

  // Synchronize state during rendering when card changes
  if (card !== prevCard) {
    setPrevCard(card);
    setActivePreset(null);
    setProviderKind(card?.provider_kind ?? 'OIDC');
    setSlug(card?.slug ?? '');
    setSlugCustomized(false);
    setDisplayName(card?.display_name ?? '');
    setButtonSubtext(card?.button_subtext ?? '');
    setIconPreset(card?.icon_preset ?? 'shield');
    setIsEnabled(card?.is_enabled ?? true);
    setAutoProvisionUsers(card?.auto_provision_users ?? true);
    setAllowedEmailDomains(card?.allowed_email_domains.join(', ') ?? '');

    const pub = card?.public_config;
    if (pub?.access_mode === 'group_restricted' || (Array.isArray(pub?.admin_allowlist) && pub.admin_allowlist.length > 0)) {
      setAccessPolicyMode('restricted');
    } else {
      setAccessPolicyMode('any_user');
    }
    setAdminAllowlist(Array.isArray(pub?.admin_allowlist) ? pub.admin_allowlist.join(', ') : '');
    setUserAllowlist(Array.isArray(pub?.user_allowlist) ? pub.user_allowlist.join(', ') : '');
    setAdminGroups(Array.isArray(pub?.admin_groups) ? pub.admin_groups.join(', ') : '');
    setUserGroups(Array.isArray(pub?.user_groups) ? pub.user_groups.join(', ') : '');

    setIssuerUrl(typeof pub?.issuer === 'string' ? pub.issuer : (typeof pub?.issuer_url === 'string' ? pub.issuer_url : ''));
    setClientId(typeof pub?.client_id === 'string' ? pub.client_id : '');
    setAuthorizationEndpoint(typeof pub?.authorization_endpoint === 'string' ? pub.authorization_endpoint : '');
    setTokenEndpoint(typeof pub?.token_endpoint === 'string' ? pub.token_endpoint : '');
    setUserinfoEndpoint(typeof pub?.userinfo_endpoint === 'string' ? pub.userinfo_endpoint : '');

    const rawScopes = pub?.scopes;
    setScopes(Array.isArray(rawScopes) ? rawScopes.join(', ') : (typeof rawScopes === 'string' ? rawScopes : 'openid, profile, email'));
    setTokenAuthMethod(
      pub?.client_auth === 'private_key_jwt' || pub?.token_auth_method === 'private_key_jwt'
        ? 'private_key_jwt'
        : 'client_secret_basic',
    );

    setServerUrl(typeof pub?.url === 'string' ? pub.url : (typeof pub?.server_url === 'string' ? pub.server_url : ''));
    setStartTls(Boolean(pub?.transport_mode === 'starttls' || pub?.start_tls));
    setBindDn(typeof pub?.service_bind_dn === 'string' ? pub.service_bind_dn : (typeof pub?.bind_dn === 'string' ? pub.bind_dn : ''));
    setBaseDn(typeof pub?.base_dn === 'string' ? pub.base_dn : '');
    setUserFilter(
      typeof pub?.user_search_filter === 'string'
        ? pub.user_search_filter
        : (typeof pub?.user_filter === 'string' ? pub.user_filter : '(sAMAccountName={username})'),
    );
    setSubjectAttribute(typeof pub?.subject_attribute === 'string' ? pub.subject_attribute : 'objectGUID');
    setEmailAttribute(typeof pub?.email_attribute === 'string' ? pub.email_attribute : 'mail');
    setDisplayNameAttribute(typeof pub?.display_name_attribute === 'string' ? pub.display_name_attribute : 'displayName');
    setCaPem(typeof pub?.ca_cert_pem === 'string' ? pub.ca_cert_pem : (typeof pub?.ca_pem === 'string' ? pub.ca_pem : ''));

    const pins = pub?.spki_sha256_pins;
    setSpkiPin(Array.isArray(pins) && pins.length > 0 ? (pins[0] as string) : (typeof pub?.spki_sha256_pin === 'string' ? pub.spki_sha256_pin : ''));

    setSecretInput('');
    setReplaceSecret(!card);
    setGoogleJsonPasteText('');
    setGoogleJsonError(null);
    setFormError(null);
    setFieldErrors({});
  }

  // SEC-WEBUI-003: Unconditionally wipe volatile secret state whenever drawer closes or reopens
  if (isOpen !== prevIsOpen) {
    setPrevIsOpen(isOpen);
    if (!isOpen) {
      setSecretInput('');
      setReplaceSecret(!card);
      setGoogleJsonPasteText('');
      setGoogleJsonError(null);
    }
  }

  const wipeVolatileSecrets = useCallback(() => {
    setSecretInput('');
    setReplaceSecret(!card);
    setGoogleJsonPasteText('');
    setGoogleJsonError(null);
    if (fileInputRef.current) {
      fileInputRef.current.value = '';
    }
  }, [card]);

  useEffect(() => {
    return () => {
      setSecretInput('');
      setGoogleJsonPasteText('');
    };
  }, []);

  const handleClose = useCallback(() => {
    wipeVolatileSecrets();
    onClose();
  }, [wipeVolatileSecrets, onClose]);

  const isDirty = React.useMemo(() => {
    if (!isOpen) return false;
    if (!card) {
      return Boolean(
        displayName.trim() ||
        slug.trim() ||
        buttonSubtext.trim() ||
        secretInput.trim() ||
        allowedEmailDomains.trim() ||
        activePreset !== null ||
        slugCustomized ||
        clientId.trim() ||
        issuerUrl.trim() ||
        serverUrl.trim() ||
        bindDn.trim() ||
        baseDn.trim()
      );
    }
    const cardDomains = Array.isArray(card.allowed_email_domains)
      ? card.allowed_email_domains.join(', ')
      : '';
    const cardPub = card.public_config;
    return (
      displayName !== card.display_name ||
      slug !== card.slug ||
      buttonSubtext !== (card.button_subtext ?? '') ||
      secretInput.trim() !== '' ||
      isEnabled !== card.is_enabled ||
      autoProvisionUsers !== card.auto_provision_users ||
      allowedEmailDomains !== cardDomains ||
      iconPreset !== card.icon_preset ||
      clientId !== (typeof cardPub.client_id === 'string' ? cardPub.client_id : '') ||
      issuerUrl !== (typeof cardPub.issuer === 'string' ? cardPub.issuer : (typeof cardPub.issuer_url === 'string' ? cardPub.issuer_url : '')) ||
      serverUrl !== (typeof cardPub.url === 'string' ? cardPub.url : (typeof cardPub.server_url === 'string' ? cardPub.server_url : '')) ||
      bindDn !== (typeof cardPub.service_bind_dn === 'string' ? cardPub.service_bind_dn : (typeof cardPub.bind_dn === 'string' ? cardPub.bind_dn : '')) ||
      baseDn !== (typeof cardPub.base_dn === 'string' ? cardPub.base_dn : '')
    );
  }, [
    isOpen,
    card,
    displayName,
    slug,
    buttonSubtext,
    secretInput,
    isEnabled,
    autoProvisionUsers,
    allowedEmailDomains,
    iconPreset,
    activePreset,
    slugCustomized,
    clientId,
    issuerUrl,
    serverUrl,
    bindDn,
    baseDn,
  ]);

  useAal2DirtyKeepalive(isDirty);


  // Accessibility: unified focus trap, initial primary input focus, & layered Escape (KAN-560)
  useFocusTrap(isOpen, drawerRef, {
    autoFocus: true,
    onEscape: handleClose,
  });

  const backdropDismissProps = useBackdropDismiss(handleClose, {
    enabled: isOpen,
    shouldDismiss: () => !isSubmitting && !isTopLevelOverlayOpen(),
  });

  if (!isOpen) return null;


  const processGoogleJsonContent = (rawText: string) => {
    setGoogleJsonError(null);
    try {
      if (rawText.length > 32768) {
        setGoogleJsonError('Google OAuth JSON exceeds maximum allowed size of 32,768 bytes.');
        return;
      }
      interface GoogleClientSecretWeb {
        client_id?: unknown;
        client_secret?: unknown;
        auth_uri?: unknown;
        token_uri?: unknown;
        project_id?: unknown;
        redirect_uris?: unknown;
        javascript_origins?: unknown;
      }
      interface GoogleClientSecretPayload {
        web?: GoogleClientSecretWeb;
        installed?: unknown;
      }
      const parsed = JSON.parse(rawText) as GoogleClientSecretPayload;
      if (parsed.installed && !parsed.web) {
        setGoogleJsonError('Google OAuth JSON is for an Installed/Desktop client; create a Web application OAuth client in Google Cloud Console.');
        return;
      }
      if (!parsed.web || typeof parsed.web !== 'object') {
        setGoogleJsonError("Google OAuth JSON must contain a top-level 'web' configuration object.");
        return;
      }
      const web = parsed.web;
      if (typeof web.client_id !== 'string' || !web.client_id) {
        setGoogleJsonError("Field 'client_id' is missing or invalid in Google JSON.");
        return;
      }
      if (typeof web.client_secret !== 'string' || !web.client_secret) {
        setGoogleJsonError("Field 'client_secret' is missing or invalid in Google JSON.");
        return;
      }

      const allowedAuth = ['https://accounts.google.com/o/oauth2/auth', 'https://accounts.google.com/o/oauth2/v2/auth'];
      const allowedToken = ['https://oauth2.googleapis.com/token', 'https://accounts.google.com/o/oauth2/token', 'https://www.googleapis.com/oauth2/v4/token'];
      if (typeof web.auth_uri === 'string' && !allowedAuth.includes(web.auth_uri)) {
        setGoogleJsonError("Field 'auth_uri' does not match allowed Google authorization endpoints.");
        return;
      }
      if (typeof web.token_uri === 'string' && !allowedToken.includes(web.token_uri)) {
        setGoogleJsonError("Field 'token_uri' does not match allowed Google token endpoints.");
        return;
      }

      const activeSlug = slug.trim() || 'google-oauth';
      const expectedCallback = `${window.location.origin}/api/v1/auth/oidc/${activeSlug}/callback`;
      const redirectUris: string[] = Array.isArray(web.redirect_uris)
        ? web.redirect_uris.filter((item): item is string => typeof item === 'string')
        : [];
      const isMatched = redirectUris.includes(expectedCallback);

      setClientId(web.client_id);
      setSecretInput(web.client_secret);
      setReplaceSecret(true);
      setIssuerUrl('https://accounts.google.com');
      setProviderKind('OIDC');
      setIconPreset('google');
      if (!slug.trim()) setSlug('google-oauth');
      if (!displayName.trim()) setDisplayName('Google Workspace');
      if (!buttonSubtext.trim()) setButtonSubtext('Sign in with your Google account');
      setScopes('openid, profile, email');

      setGoogleJsonPreview({
        client_id: web.client_id,
        project_id: typeof web.project_id === 'string' ? web.project_id : null,
        issuer: 'https://accounts.google.com',
        redirect_uris: redirectUris,
        javascript_origins: Array.isArray(web.javascript_origins)
          ? web.javascript_origins.filter((item): item is string => typeof item === 'string')
          : [],
        expected_callback_uri: expectedCallback,
        callback_uri_matched: isMatched,
        has_client_secret: true,
      });

      if (fileInputRef.current) {
        fileInputRef.current.value = '';
      }
      setGoogleJsonPasteText('');
    } catch (err: unknown) {
      setGoogleJsonError('Failed to parse JSON: ' + (err instanceof Error ? err.message : String(err)));
    }
  };

  // 1-Click Preset applier
  const applyPreset = (preset: ProviderPreset) => {
    setActivePreset(preset);
    setFieldErrors({});

    if (preset === 'google') {
      setProviderKind('OIDC');
      setSlug('google-oauth');
      setDisplayName('Google Workspace');
      setButtonSubtext('Sign in with your Google account');
      setIconPreset('google');
      setIssuerUrl('https://accounts.google.com');
      setScopes('openid, profile, email');
      setAccessPolicyMode('any_user');
    } else if (preset === 'github') {
      setProviderKind('OAUTH2');
      setSlug('github-oauth');
      setDisplayName('GitHub');
      setButtonSubtext('Sign in with your GitHub account');
      setIconPreset('github');
      setIssuerUrl('https://github.com');
      setAuthorizationEndpoint('https://github.com/login/oauth/authorize');
      setTokenEndpoint('https://github.com/login/oauth/access_token');
      setUserinfoEndpoint('https://api.github.com/user');
      setScopes('read:user, user:email');
      setAccessPolicyMode('any_user');
    } else if (preset === 'active-directory') {
      setProviderKind('LDAP');
      setSlug('ad-ldap');
      setDisplayName('Active Directory');
      setButtonSubtext('Sign in with Windows / AD domain credentials');
      setIconPreset('active-directory');
      setServerUrl('ldaps://ad.corp.local:636');
      setUserFilter('(&(objectCategory=person)(objectClass=user)(sAMAccountName={username}))');
      setSubjectAttribute('objectGUID');
      setEmailAttribute('mail');
      setDisplayNameAttribute('displayName');
      setStartTls(false);
      setAccessPolicyMode('any_user');
    } else if (preset === 'openldap') {
      setProviderKind('LDAP');
      setSlug('openldap');
      setDisplayName('OpenLDAP');
      setButtonSubtext('Sign in with LDAP directory credentials');
      setIconPreset('ldap');
      setServerUrl('ldaps://ldap.corp.local:636');
      setUserFilter('(&(objectClass=person)(uid={username}))');
      setSubjectAttribute('entryUUID');
      setEmailAttribute('mail');
      setDisplayNameAttribute('cn');
      setStartTls(false);
      setAccessPolicyMode('any_user');
    } else {
      setProviderKind('OIDC');
      setSlug('oauth1');
      setDisplayName('Custom SSO');
      setButtonSubtext('Sign in with Single Sign-On');
      setIconPreset('key');
      setScopes('openid, profile, email');
      setAccessPolicyMode('any_user');
    }
  };

  // Enforce LDAP start_tls locked when scheme is ldap://
  const handleServerUrlChange = (val: string) => {
    setServerUrl(val);
    if (val.trim().toLowerCase().startsWith('ldap://')) {
      setStartTls(true);
    }
  };

  const validate = (): boolean => {
    const errors: Record<string, string> = {};

    if (!isEdit) {
      if (!slug.trim()) {
        errors.slug = 'Slug is required.';
      } else if (!SLUG_REGEX.test(slug.trim())) {
        errors.slug = 'Slug must be 3-48 lowercase alphanumeric characters or hyphens.';
      }
    }

    if (!displayName.trim() || displayName.length > 80) {
      errors.displayName = 'Display name must be between 1 and 80 characters.';
    }

    if (buttonSubtext.length > 120) {
      errors.buttonSubtext = 'Subtext must not exceed 120 characters.';
    }

    if (providerKind === 'OIDC' || providerKind === 'OAUTH2') {
      if (!clientId.trim()) {
        errors.clientId = 'Client ID is required.';
      }

      if (issuerUrl.trim() && !issuerUrl.trim().toLowerCase().startsWith('https://')) {
        errors.issuerUrl = 'Issuer URL must use HTTPS.';
      }
    }

    if (providerKind === 'LDAP') {
      const sUrl = serverUrl.trim().toLowerCase();
      if (!sUrl) {
        errors.serverUrl = 'Server URL is required.';
      } else if (!sUrl.startsWith('ldaps://') && !sUrl.startsWith('ldap://')) {
        errors.serverUrl = 'Server URL must start with ldaps:// or ldap://';
      } else if (sUrl.startsWith('ldap://') && !startTls) {
        errors.serverUrl = 'ldap:// requires StartTLS to be enabled.';
      }

      if (!bindDn.trim()) {
        errors.bindDn = 'Bind DN is required.';
      }
      if (!baseDn.trim()) {
        errors.baseDn = 'Base DN is required.';
      }

      if (spkiPin.trim() && !SPKI_REGEX.test(spkiPin.trim())) {
        errors.spkiPin = 'SPKI pin must be exactly 64 hexadecimal characters.';
      }

      if (caPem.trim() && !caPem.includes('-----BEGIN CERTIFICATE-----')) {
        errors.caPem = 'CA certificate must begin with -----BEGIN CERTIFICATE-----';
      }
    }

    setFieldErrors(errors);
    return Object.keys(errors).length === 0;
  };

  const constructPayload = (): CreateAuthCardPayload => {
    const domains = allowedEmailDomains
      .split(',')
      .map((d) => d.trim().toLowerCase())
      .filter(Boolean);

    const parseList = (str: string) =>
      str
        .split(',')
        .map((s) => s.trim())
        .filter(Boolean);

    let publicConfig: Record<string, unknown> = {};

    if (providerKind === 'OIDC' || providerKind === 'OAUTH2') {
      const scopeList = parseList(scopes);
      publicConfig = {
        kind: providerKind,
        client_id: clientId.trim(),
        scopes: scopeList.length > 0 ? scopeList : ['openid', 'profile', 'email'],
        client_auth: tokenAuthMethod,
        ...(issuerUrl.trim() ? { issuer: issuerUrl.trim() } : {}),
        ...(authorizationEndpoint.trim() ? { authorization_endpoint: authorizationEndpoint.trim() } : {}),
        ...(tokenEndpoint.trim() ? { token_endpoint: tokenEndpoint.trim() } : {}),
        ...(userinfoEndpoint.trim() ? { userinfo_endpoint: userinfoEndpoint.trim() } : {}),
        admin_allowlist: accessPolicyMode === 'restricted' ? parseList(adminAllowlist) : [],
        user_allowlist: accessPolicyMode === 'restricted' ? parseList(userAllowlist) : [],
      };
    } else if (providerKind === 'LDAP') {
      const isLdapScheme = serverUrl.trim().toLowerCase().startsWith('ldap://');
      const transportMode = isLdapScheme || startTls ? 'starttls' : 'ldaps';
      publicConfig = {
        kind: 'LDAP',
        url: serverUrl.trim(),
        transport_mode: transportMode,
        service_bind_dn: bindDn.trim(),
        base_dn: baseDn.trim(),
        user_search_filter: userFilter.trim(),
        subject_attribute: subjectAttribute.trim() || 'objectGUID',
        email_attribute: emailAttribute.trim() || 'mail',
        display_name_attribute: displayNameAttribute.trim() || 'displayName',
        access_mode: accessPolicyMode === 'restricted' ? 'group_restricted' : 'any_user',
        admin_groups: accessPolicyMode === 'restricted' ? parseList(adminGroups) : [],
        user_groups: accessPolicyMode === 'restricted' ? parseList(userGroups) : [],
        ...(caPem.trim() ? { ca_cert_pem: caPem.trim() } : {}),
        ...(spkiPin.trim() ? { spki_sha256_pins: [spkiPin.trim()] } : {}),
      };
    } else {
      publicConfig = card?.public_config ?? {};
    }

    const effectiveSlug = slug.trim() || (providerKind === 'LDAP' ? 'ldap1' : 'oauth1');

    return {
      provider_kind: providerKind,
      slug: effectiveSlug,
      display_name: displayName.trim() || effectiveSlug,
      button_subtext: buttonSubtext.trim() || null,
      icon_preset: iconPreset,
      is_enabled: isEnabled,
      auto_provision_users: autoProvisionUsers,
      allowed_email_domains: domains,
      public_config: publicConfig,
      ...(secretInput.trim() ? { secret: secretInput.trim() } : {}),
      ...(googleJsonPasteText.trim() ? { google_oauth_json: googleJsonPasteText.trim() } : {}),
    };
  };

  const handleTestHandshake = async () => {
    setIsTestingHandshake(true);
    setHandshakeResult(null);
    try {
      const payload = constructPayload();
      let res: TestHandshakeResult;
      if (onTestHandshake) {
        res = await onTestHandshake(card, payload);
      } else if (card?.id) {
        res = await testAuthCardHandshake(card.id);
      } else {
        res = await testDraftAuthCardHandshake(payload);
      }
      const isHealthy = res.last_health_status === 'HEALTHY' || res.status === 'OK' || res.ok;
      setHandshakeResult({
        status: isHealthy ? 'healthy' : 'failed',
        message: res.check_summary ?? (isHealthy ? 'Handshake healthy' : 'Handshake probe failed'),
      });
    } catch (err: unknown) {
      if (isAal2StepUpCancelled(err)) {
        return;
      }
      setHandshakeResult({
        status: 'failed',
        message: err instanceof Error ? err.message : 'Handshake test failed',
      });
    } finally {
      setIsTestingHandshake(false);
    }
  };

  const handleSubmit = async (e: React.SyntheticEvent) => {
    e.preventDefault();

    if (!validate()) {
      return;
    }

    setIsSubmitting(true);
    setFormError(null);

    const fullPayload = constructPayload();
    const domains = fullPayload.allowed_email_domains;
    const publicConfig = fullPayload.public_config;
    const effectiveSlug = fullPayload.slug;

    try {
      if (isEdit) {
        const payload: UpdateAuthCardPayload = {
          display_name: displayName.trim(),
          button_subtext: buttonSubtext.trim() || null,
          icon_preset: iconPreset,
          is_enabled: isEnabled,
          auto_provision_users: autoProvisionUsers,
          allowed_email_domains: domains,
          public_config: publicConfig,
        };

        if (replaceSecret && secretInput.trim()) {
          payload.secret = secretInput.trim();
        }

        await onSave(payload, true);
      } else {
        const payload: CreateAuthCardPayload = {
          provider_kind: providerKind,
          slug: effectiveSlug,
          display_name: displayName.trim(),
          button_subtext: buttonSubtext.trim() || null,
          icon_preset: iconPreset,
          is_enabled: isEnabled,
          auto_provision_users: autoProvisionUsers,
          allowed_email_domains: domains,
          public_config: publicConfig,
          ...(secretInput.trim() ? { secret: secretInput.trim() } : {}),
        };

        await onSave(payload, false);
      }

      wipeVolatileSecrets();
      onClose();
    } catch (err: unknown) {
      if (isAal2StepUpCancelled(err)) {
        return;
      }
      if (err instanceof Error) {
        setFormError(err.message);
      } else {
        setFormError('Failed to save authentication card.');
      }
    } finally {
      setIsSubmitting(false);
    }
  };

  const secretPlaceholder =
    isEdit && card?.has_secret
      ? `Stored encrypted (dek_kid: ${card.dek_kid ?? 'active'}) - leave blank to keep current secret`
      : 'Enter secret value';

  const activeAdvancedCount = (() => {
    let count = 0;
    if (slugCustomized && slug.trim()) count += 1;
    if (buttonSubtext.trim()) count += 1;
    if (iconPreset && iconPreset !== (providerKind === 'LDAP' ? 'ldap' : 'shield')) count += 1;
    if (!autoProvisionUsers) count += 1;
    if (allowedEmailDomains.trim()) count += 1;
    if (accessPolicyMode === 'restricted') count += 1;
    if (providerKind === 'OIDC' || providerKind === 'OAUTH2') {
      if (scopes.trim() && scopes.trim() !== 'openid, profile, email') count += 1;
      if (tokenAuthMethod !== 'client_secret_basic') count += 1;
      if (googleJsonPreview) count += 1;
    } else if (providerKind === 'LDAP') {
      if (startTls) count += 1;
      if (
        userFilter.trim() &&
        userFilter.trim() !== '(sAMAccountName={username})' &&
        userFilter.trim() !== '(&(objectClass=person)(uid={username}))'
      ) {
        count += 1;
      }
      if (subjectAttribute.trim() && subjectAttribute.trim() !== 'objectGUID') count += 1;
      if (emailAttribute.trim() && emailAttribute.trim() !== 'mail') count += 1;
      if (displayNameAttribute.trim() && displayNameAttribute.trim() !== 'displayName') count += 1;
      if (spkiPin.trim()) count += 1;
      if (caPem.trim()) count += 1;
    }
    return count;
  })();

  const hasAdvancedErrors = Boolean(
    (fieldErrors.slug ??
      fieldErrors.buttonSubtext ??
      fieldErrors.spkiPin ??
      fieldErrors.caPem ??
      googleJsonError),
  );

  return (
    <div className="auth-drawer-backdrop" role="presentation" {...backdropDismissProps}>
      <div
        ref={drawerRef}
        className="auth-editor-drawer"
        role="dialog"
        aria-modal="true"
        aria-labelledby="drawer-title"
      >
        <div className="auth-editor-header">
          <h2 id="drawer-title" className="auth-editor-title">
            {card ? `Edit ${card.display_name}` : 'Add Authentication Card'}
          </h2>
          <div className="auth-editor-header-actions">
            <StudioDocLink
              href="/docs/multi-card-authentication-studio#admin-authentication-studio"
              title="Multi-Card Authentication Studio Documentation"
              testId="auth-drawer-doc-link"
            />
            <button
              type="button"
              className="auth-btn-secondary"
              onClick={handleClose}
              aria-label="Close dialog"
            >
              <svg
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

        {formError ? (
          <div className="auth-editor-error" role="alert">
            {formError}
          </div>
        ) : null}

        {/* 1-Click Provider Presets */}
        {!isEdit ? (
          <div className="auth-presets-bar">
            <span className="auth-presets-label">1-Click Provider Presets</span>
            <div className="auth-presets-list">
              <button
                type="button"
                className={`auth-preset-btn ${activePreset === 'google' ? 'auth-preset-btn--active' : ''}`}
                onClick={() => { applyPreset('google'); }} aria-pressed={activePreset === 'google'}
                data-testid="preset-google"
              >
                <Google size={14} className="auth-preset-icon" />
                <span>Google (OAuth 2.0)</span>
              </button>
              <button
                type="button"
                className={`auth-preset-btn ${activePreset === 'github' ? 'auth-preset-btn--active' : ''}`}
                onClick={() => { applyPreset('github'); }} aria-pressed={activePreset === 'github'}
                data-testid="preset-github"
              >
                <GitHub size={14} className="auth-preset-icon" />
                <span>GitHub (OAuth 2.0)</span>
              </button>
              <button
                type="button"
                className={`auth-preset-btn ${activePreset === 'active-directory' ? 'auth-preset-btn--active' : ''}`}
                onClick={() => { applyPreset('active-directory'); }} aria-pressed={activePreset === 'active-directory'}
                data-testid="preset-active-directory"
              >
                <ActiveDirectory size={14} className="auth-preset-icon" />
                <span>Active Directory (sAMAccountName)</span>
              </button>
              <button
                type="button"
                className={`auth-preset-btn ${activePreset === 'openldap' ? 'auth-preset-btn--active' : ''}`}
                onClick={() => { applyPreset('openldap'); }} aria-pressed={activePreset === 'openldap'}
                data-testid="preset-openldap"
              >
                <Ldap size={14} className="auth-preset-icon" />
                <span>Standard LDAP (OpenLDAP)</span>
              </button>
              <button
                type="button"
                className={`auth-preset-btn ${activePreset === 'custom-oauth' ? 'auth-preset-btn--active' : ''}`}
                onClick={() => { applyPreset('custom-oauth'); }} aria-pressed={activePreset === 'custom-oauth'}
                data-testid="preset-custom-oauth"
              >
                <Key size={14} className="auth-preset-icon" />
                <span>Custom OAuth 2.0 / OIDC</span>
              </button>
            </div>
          </div>
        ) : null}

        <form
          onSubmit={(e) => { void handleSubmit(e); }}
          noValidate
          autoComplete="off"
          data-form-type="other"
        >
          {card?.provider_kind === 'LOCAL_ADMIN' ? (
            <div>
              <div className="auth-editor-section-title">Local Administrator Security Policy</div>
              <div className="auth-editor-prop-row">
                <span className="auth-editor-label">
                  <span>Security Profile</span>
                  <FieldHelpHint
                    title="Local Administrator Security Profile"
                    summary="Argon2id hashing with server HMAC pepper and mandatory Passkey or TOTP (AAL2) step-up."
                    defaultValue="Argon2id (m=64MiB, t=3, p=4) + AAL2"
                    docHref="/docs/multi-card-authentication-studio#password-security"
                    testId="card-local-admin-security-help"
                  />
                </span>
                <EmojiHint
                  kind="restricted"
                  label="Local Admin security"
                  content="Argon2id (m=64MiB, t=3, p=4) + server HMAC pepper + mandatory Passkey or TOTP (AAL2)."
                />
              </div>
              <p className="auth-card-subtext">
                Local Administrator passwords use Argon2id hashing with server HMAC pepper and mandatory Passkey or TOTP (AAL2) step-up.
              </p>
            </div>
          ) : (
            <>
              {/* SECTION 1: MANDATORY / PRIMARY SETTINGS */}
              <div className="auth-editor-section-title">Mandatory Settings</div>

              {/* Provider Kind */}
              <div className="auth-editor-prop-row">
                <div className="auth-editor-label">
                  <label htmlFor="card-provider-kind">Provider Kind</label>
                  <FieldHelpHint
                    title="Provider Kind"
                    summary="Authentication protocol and provider engine (OIDC, OAuth 2.0, or LDAP/Active Directory)."
                    defaultValue="OIDC"
                    validValues={[
                      { label: 'OIDC', description: 'OpenID Connect identity provider (Google, Okta, Keycloak).' },
                      { label: 'OAuth 2.0', description: 'Standard OAuth 2.0 authorization server (GitHub, GitLab).' },
                      { label: 'LDAP / Active Directory', description: 'Enterprise directory service with LDAPS/StartTLS.' },
                    ]}
                    docHref="/docs/multi-card-authentication-studio#studio-controls-and-capabilities"
                    testId="card-provider-kind-help"
                  />
                </div>
                <select
                  id="card-provider-kind"
                  className="auth-editor-select"
                  value={providerKind}
                  onChange={(e) => {
                    setProviderKind(e.target.value as ProviderKind);
                  }}
                  disabled={isEdit || isSubmitting}
                >
                  <option value="OIDC">OIDC</option>
                  <option value="OAUTH2">OAuth 2.0</option>
                  <option value="LDAP">LDAP / Active Directory</option>
                  {isEdit && providerKind === 'LOCAL_ADMIN' ? (
                    <option value="LOCAL_ADMIN">Local Administrator</option>
                  ) : null}
                </select>
              </div>

              {/* Display Name */}
              <div className="auth-editor-prop-row">
                <div className="auth-editor-label">
                  <label htmlFor="card-display-name">Display Name</label>
                  <FieldHelpHint
                    title="Display Name"
                    summary="User-facing title shown on the login button and admin cards."
                    defaultValue="None (Required)"
                    example="Google Workspace, Corporate Active Directory"
                    docHref="/docs/multi-card-authentication-studio#multi-card-login-experience"
                    testId="card-display-name-help"
                  />
                </div>
                <input
                  id="card-display-name"
                  type="text"
                  className="auth-editor-input"
                  aria-invalid={Boolean(fieldErrors.displayName)}
                  aria-describedby={fieldErrors.displayName ? 'card-display-name-error' : undefined}
                  value={displayName}
                  onChange={(e) => {
                    const val = e.target.value;
                    setDisplayName(val);
                    if (!isEdit && !slugCustomized) {
                      const autoSlug = val
                        .toLowerCase()
                        .replace(/[^a-z0-9]+/g, '-')
                        .replace(/^-+|-+$/g, '')
                        .slice(0, 48);
                      setSlug(autoSlug);
                    }
                  }}
                  disabled={isSubmitting}
                  placeholder="e.g. Google Workspace, Corporate Active Directory"
                  maxLength={80}
                  required
                />
              </div>
              {fieldErrors.displayName ? (
                <div className="auth-editor-error" id="card-display-name-error" role="alert">{fieldErrors.displayName}</div>
              ) : null}

              {/* Enable Card Toggle */}
              <div className="auth-editor-prop-row">
                <div className="auth-editor-label">
                  <label htmlFor="card-is-enabled">Enable Card</label>
                  <FieldHelpHint
                    title="Enable Card"
                    summary="Toggle whether this authentication card is active and visible on the login surface."
                    defaultValue="Enabled"
                    validValues={['Enabled (Active)', 'Disabled (Hidden)']}
                    docHref="/docs/multi-card-authentication-studio#studio-controls-and-capabilities"
                    testId="card-is-enabled-help"
                  />
                </div>
                <input
                  id="card-is-enabled"
                  type="checkbox"
                  checked={isEnabled}
                  onChange={(e) => {
                    setIsEnabled(e.target.checked);
                  }}
                  disabled={isSubmitting}
                />
              </div>

              {/* Primary Connection Settings: OIDC / OAuth 2.0 */}
              {providerKind === 'OIDC' || providerKind === 'OAUTH2' ? (
                <div>
                  <div className="auth-editor-prop-row">
                    <div className="auth-editor-label">
                  <label htmlFor="card-issuer-url">Issuer URL</label>
                  <FieldHelpHint
                        title="Issuer URL"
                        summary="OpenID Connect discovery endpoint base URL (fetches .well-known/openid-configuration)."
                        defaultValue="None (Required for OIDC)"
                        example="https://accounts.google.com"
                        docHref="/docs/multi-card-authentication-studio#openid-connect-and-google-oauth-sso"
                        testId="card-issuer-url-help"
                      />
                </div>
                    <input
                      id="card-issuer-url"
                      type="url"
                      className="auth-editor-input"
                      aria-invalid={Boolean(fieldErrors.issuerUrl)}
                      aria-describedby={fieldErrors.issuerUrl ? 'card-issuer-url-error' : undefined}
                      value={issuerUrl}
                      onChange={(e) => {
                        setIssuerUrl(e.target.value);
                      }}
                      disabled={isSubmitting}
                      placeholder="https://accounts.google.com"
                      required={providerKind === 'OIDC'}
                    />
                  </div>
                  {fieldErrors.issuerUrl ? (
                    <div className="auth-editor-error" id="card-issuer-url-error" role="alert">{fieldErrors.issuerUrl}</div>
                  ) : null}

                  <div className="auth-editor-prop-row">
                    <div className="auth-editor-label">
                  <label htmlFor="card-callback-url">Authorized Redirect URI (Callback URL)</label>
                  <FieldHelpHint
                        title="Authorized Redirect URI"
                        summary="Read-only callback URL to register in your identity provider console."
                        docHref="/docs/multi-card-authentication-studio#step-by-step-guide-configuring-google-and-keycloak-oidc"
                        testId="card-callback-url-help"
                      />
                </div>
                    <div className="auth-editor-input-group">
                      <input
                        id="card-callback-url"
                        data-testid="oauth-callback-url"
                        type="text"
                        className="auth-editor-input"
                        value={
                          `${window.location.origin}/api/v1/auth/oidc/${slug.trim() || 'oauth1'}/callback`
                        }
                        readOnly
                      />
                      <button
                        type="button"
                        className="auth-btn-secondary"
                        onClick={() => {
                          const url = `${window.location.origin}/api/v1/auth/oidc/${slug.trim() || 'oauth1'}/callback`;
                          void navigator.clipboard.writeText(url);
                          setCopiedCallback(true);
                          setTimeout(() => {
                            setCopiedCallback(false);
                          }, 2000);
                        }}
                        data-testid="copy-callback-url-btn"
                      >
                        {copiedCallback ? 'Copied!' : 'Copy'}
                      </button>
                    </div>
                  </div>
                  <div className="auth-field-helper">
                    Add this URL to your Identity Provider authorized redirect URIs.
                  </div>
                  {typeof window !== 'undefined' &&
                    (window.location.hostname === 'localhost' ||
                      window.location.hostname === '127.0.0.1' ||
                      window.location.origin.includes('localhost') ||
                      window.location.origin.includes('127.0.0.1')) && (
                    <div className="auth-localhost-warning" data-testid="oidc-localhost-warning" role="note">
                      <span>Notice: You are running on a local origin ({window.location.origin}). Most production Identity Providers require HTTPS or exact port registration for redirect URIs.</span>
                    </div>
                  )}

                  <div className="auth-editor-prop-row">
                    <span className="auth-editor-label">
                      <span>Authorized JavaScript Origin</span>
                  <FieldHelpHint
                        title="Authorized JavaScript Origin"
                        summary="Origin domain registered with external OAuth identity providers for CORS and popup authentication flows."
                        docHref="/docs/multi-card-authentication-studio#openid-connect-and-google-oauth-sso"
                        testId="card-js-origin-help"
                      />
                    </span>
                    <span className="auth-field-helper" data-testid="oauth-js-origin">
                      {window.location.origin}
                    </span>
                  </div>

                  <div className="auth-editor-prop-row">
                    <div className="auth-editor-label">
                  <label htmlFor="card-client-id">Client ID</label>
                  <FieldHelpHint
                        title="Client ID"
                        summary="OAuth 2.0 client identifier assigned by the identity provider."
                        defaultValue="None (Required)"
                        docHref="/docs/multi-card-authentication-studio#openid-connect-and-google-oauth-sso"
                        testId="card-client-id-help"
                      />
                </div>
                    <input
                      id="card-client-id"
                      type="text"
                      className="auth-editor-input"
                      aria-invalid={Boolean(fieldErrors.clientId)}
                      aria-describedby={fieldErrors.clientId ? 'card-client-id-error' : undefined}
                      value={clientId}
                      onChange={(e) => {
                        setClientId(e.target.value);
                      }}
                      disabled={isSubmitting}
                      placeholder="e.g. 123456789-abcdef.apps.googleusercontent.com"
                      required
                    />
                  </div>
                  {fieldErrors.clientId ? (
                    <div className="auth-editor-error" id="card-client-id-error" role="alert">{fieldErrors.clientId}</div>
                  ) : null}

                  <div className="auth-editor-prop-row">
                    <div className="auth-editor-label">
                  <label htmlFor="card-secret">Client Secret</label>
                  <FieldHelpHint
                        title="Client Secret"
                        summary="Confidential client secret encrypted at rest using envelope encryption (MASTER_KEK)."
                        defaultValue="None (Required on initial creation)"
                        docHref="/docs/multi-card-authentication-studio#envelope-encryption-master-kek"
                        testId="card-secret-help"
                      />
                </div>
                    <input
                      id="card-secret"
                      type="text"
                      className="auth-editor-input kb-masked-api-key"
                      autoComplete="off"
                      spellCheck={false}
                      autoCorrect="off"
                      autoCapitalize="off"
                      inputMode="text"
                      data-1p-ignore="true"
                      data-lpignore="true"
                      data-bwignore="true"
                      data-form-type="other"
                      value={getMaskedSecretDisplayValue(secretInput, false, isWebkitMasked)}
                      onChange={(e) => {
                        setSecretInput(
                          resolveNextSecretValue(
                            secretInput,
                            e.target.value,
                            e.target.selectionStart,
                            false,
                            isWebkitMasked,
                          ),
                        );
                      }}
                      onCopy={(e) => { e.preventDefault(); }}
                      onCut={(e) => { e.preventDefault(); }}
                      disabled={isSubmitting || (isEdit && !replaceSecret)}
                      placeholder={secretPlaceholder}
                    />
                  </div>

                  {isEdit && card?.has_secret ? (
                    <div className="auth-editor-prop-row">
                      <div className="auth-editor-label">
                  <label htmlFor="card-replace-secret">Replace Stored Secret</label>
                  <FieldHelpHint
                          title="Replace Stored Secret"
                          summary="Enable to rotate or overwrite the stored encrypted client secret."
                          defaultValue="Unchecked (Preserve existing secret)"
                          docHref="/docs/multi-card-authentication-studio#envelope-encryption-master-kek"
                          testId="card-replace-secret-help"
                        />
                </div>
                      <input
                        id="card-replace-secret"
                        type="checkbox"
                        checked={replaceSecret}
                        onChange={(e) => {
                          setReplaceSecret(e.target.checked);
                          if (!e.target.checked) setSecretInput('');
                        }}
                        disabled={isSubmitting}
                      />
                    </div>
                  ) : null}
                </div>
              ) : providerKind === 'LDAP' ? (
                <div>
                  <div className="auth-editor-prop-row">
                    <div className="auth-editor-label">
                  <label htmlFor="card-server-url">Server URL</label>
                  <FieldHelpHint
                        title="Server URL"
                        summary="LDAP directory server connection URI. Must use ldaps:// on port 636 for TLS encryption."
                        defaultValue="None (Required, e.g. ldaps://ad.corp.example.com:636)"
                        example="ldaps://ad.corp.example.com:636"
                        docHref="/docs/multi-card-authentication-studio#active-directory-and-ldaps-integration"
                        testId="card-server-url-help"
                      />
                </div>
                    <input
                      id="card-server-url"
                      type="text"
                      className="auth-editor-input"
                      aria-invalid={Boolean(fieldErrors.serverUrl)}
                      aria-describedby={fieldErrors.serverUrl ? 'card-server-url-error' : undefined}
                      value={serverUrl}
                      onChange={(e) => {
                        handleServerUrlChange(e.target.value);
                      }}
                      disabled={isSubmitting}
                      placeholder="ldaps://ad.corp.example.com:636"
                      required
                    />
                  </div>
                  {fieldErrors.serverUrl ? (
                    <div className="auth-editor-error" id="card-server-url-error" role="alert">{fieldErrors.serverUrl}</div>
                  ) : null}

                  <div className="auth-editor-prop-row">
                    <div className="auth-editor-label">
                  <label htmlFor="card-bind-dn">Bind DN</label>
                  <FieldHelpHint
                        title="Bind DN"
                        summary="Distinguished Name of the service account used to search and bind against directory users."
                        defaultValue="None (Required)"
                        example="cn=svc-kanban,ou=services,dc=corp,dc=com"
                        docHref="/docs/multi-card-authentication-studio#step-by-step-guide-connecting-active-directory"
                        testId="card-bind-dn-help"
                      />
                </div>
                    <input
                      id="card-bind-dn"
                      type="text"
                      className="auth-editor-input"
                      aria-invalid={Boolean(fieldErrors.bindDn)}
                      aria-describedby={fieldErrors.bindDn ? 'card-bind-dn-error' : undefined}
                      value={bindDn}
                      onChange={(e) => {
                        setBindDn(e.target.value);
                      }}
                      disabled={isSubmitting}
                      placeholder="cn=svc-kanban,ou=services,dc=corp,dc=com"
                      required
                    />
                  </div>
                  {fieldErrors.bindDn ? (
                    <div className="auth-editor-error" id="card-bind-dn-error" role="alert">{fieldErrors.bindDn}</div>
                  ) : null}

                  <div className="auth-editor-prop-row">
                    <div className="auth-editor-label">
                  <label htmlFor="card-secret">Bind DN Password</label>
                  <FieldHelpHint
                        title="Bind DN Password"
                        summary="Directory service account password encrypted at rest with MASTER_KEK."
                        defaultValue="None (Required on initial creation)"
                        docHref="/docs/multi-card-authentication-studio#envelope-encryption-master-kek"
                        testId="card-ldap-secret-help"
                      />
                </div>
                    <input
                      id="card-secret"
                      type="text"
                      className="auth-editor-input kb-masked-api-key"
                      autoComplete="off"
                      spellCheck={false}
                      autoCorrect="off"
                      autoCapitalize="off"
                      inputMode="text"
                      data-1p-ignore="true"
                      data-lpignore="true"
                      data-bwignore="true"
                      data-form-type="other"
                      value={getMaskedSecretDisplayValue(secretInput, false, isWebkitMasked)}
                      onChange={(e) => {
                        setSecretInput(
                          resolveNextSecretValue(
                            secretInput,
                            e.target.value,
                            e.target.selectionStart,
                            false,
                            isWebkitMasked,
                          ),
                        );
                      }}
                      onCopy={(e) => { e.preventDefault(); }}
                      onCut={(e) => { e.preventDefault(); }}
                      disabled={isSubmitting || (isEdit && !replaceSecret)}
                      placeholder={secretPlaceholder}
                    />
                  </div>

                  {isEdit && card?.has_secret ? (
                    <div className="auth-editor-prop-row">
                      <div className="auth-editor-label">
                  <label htmlFor="card-replace-secret">Replace Stored Secret</label>
                  <FieldHelpHint
                          title="Replace Stored Secret"
                          summary="Enable to rotate or overwrite the stored encrypted service bind DN password."
                          defaultValue="Unchecked (Preserve existing secret)"
                          docHref="/docs/multi-card-authentication-studio#envelope-encryption-master-kek"
                          testId="card-ldap-replace-secret-help"
                        />
                </div>
                      <input
                        id="card-replace-secret"
                        type="checkbox"
                        checked={replaceSecret}
                        onChange={(e) => {
                          setReplaceSecret(e.target.checked);
                          if (!e.target.checked) setSecretInput('');
                        }}
                        disabled={isSubmitting}
                      />
                    </div>
                  ) : null}

                  <div className="auth-editor-prop-row">
                    <div className="auth-editor-label">
                  <label htmlFor="card-base-dn">Base DN</label>
                  <FieldHelpHint
                        title="Base DN"
                        summary="Base Distinguished Name search subtree root containing user accounts."
                        defaultValue="None (Required)"
                        example="dc=corp,dc=com"
                        docHref="/docs/multi-card-authentication-studio#step-by-step-guide-connecting-active-directory"
                        testId="card-base-dn-help"
                      />
                </div>
                    <input
                      id="card-base-dn"
                      type="text"
                      className="auth-editor-input"
                      aria-invalid={Boolean(fieldErrors.baseDn)}
                      aria-describedby={fieldErrors.baseDn ? 'card-base-dn-error' : undefined}
                      value={baseDn}
                      onChange={(e) => {
                        setBaseDn(e.target.value);
                      }}
                      disabled={isSubmitting}
                      placeholder="dc=corp,dc=com"
                      required
                    />
                  </div>
                  {fieldErrors.baseDn ? (
                    <div className="auth-editor-error" id="card-base-dn-error" role="alert">{fieldErrors.baseDn}</div>
                  ) : null}
                </div>
              ) : null}

              {/* SECTION 2: OPTIONAL & ADVANCED SETTINGS (Progressive Disclosure) */}
              <AdvancedSection
                title="Optional & Advanced Settings"
                summary="Scopes, slug, branding, access policies, and advanced connection parameters"
                testId="auth-advanced-section"
                defaultOpen={false}
                activeOverridesCount={activeAdvancedCount}
                hasErrors={hasAdvancedErrors}
              >
                <div className="auth-editor-prop-row">
                  <div className="auth-editor-label">
                  <label htmlFor="card-slug">Slug Identifier</label>
                  <FieldHelpHint
                      title="Slug Identifier"
                      summary="Unique URL slug used for OAuth callback endpoints and card references."
                      defaultValue="Auto-generated from Display Name"
                      example="google-oauth"
                      docHref="/docs/multi-card-authentication-studio#studio-controls-and-capabilities"
                      testId="card-slug-help"
                    />
                </div>
                  <input
                    id="card-slug"
                    type="text"
                    className="auth-editor-input"
                    aria-invalid={Boolean(fieldErrors.slug)}
                    aria-describedby={fieldErrors.slug ? 'card-slug-error' : undefined}
                    value={slug}
                    onChange={(e) => {
                      setSlug(e.target.value);
                      setSlugCustomized(true);
                    }}
                    disabled={isEdit || isSubmitting}
                    placeholder="e.g. oauth1, google-oauth, ad-ldap"
                    maxLength={48}
                  />
                </div>
                {fieldErrors.slug ? (
                  <div className="auth-editor-error" id="card-slug-error" role="alert">{fieldErrors.slug}</div>
                ) : null}
                <div className="auth-field-helper">
                  Unique identifier slug for URLs and card references. Auto-generated if left blank.
                </div>

                <div className="auth-editor-prop-row">
                  <div className="auth-editor-label">
                  <label htmlFor="card-subtext">Button Subtext</label>
                  <FieldHelpHint
                      title="Button Subtext"
                      summary="Subtitle displayed directly beneath the login button to guide users."
                      example="Sign in with your work email (@corp.com)"
                      docHref="/docs/multi-card-authentication-studio#multi-card-login-experience"
                      testId="card-subtext-help"
                    />
                </div>
                  <input
                    id="card-subtext"
                    type="text"
                    className="auth-editor-input"
                    aria-invalid={Boolean(fieldErrors.buttonSubtext)}
                    aria-describedby={fieldErrors.buttonSubtext ? 'card-subtext-error' : undefined}
                    value={buttonSubtext}
                    onChange={(e) => {
                      setButtonSubtext(e.target.value);
                    }}
                    disabled={isSubmitting}
                    placeholder="e.g. Sign in with your work email (@corp.com)"
                    maxLength={120}
                  />
                </div>
                {fieldErrors.buttonSubtext ? (
                  <div className="auth-editor-error" id="card-subtext-error" role="alert">{fieldErrors.buttonSubtext}</div>
                ) : null}
                <div className="auth-field-helper">
                  Subtitle displayed directly beneath the login button to guide users.
                </div>

                <div className="auth-editor-prop-row">
                  <div className="auth-editor-label">
                  <label htmlFor="card-icon-preset">Icon Preset</label>
                  <FieldHelpHint
                      title="Icon Preset"
                      summary="Brand or icon preset rendered beside the login button and provider badge."
                      defaultValue="shield"
                      validValues={['shield', 'key', 'lock', 'globe', 'google', 'github', 'active-directory', 'ldap', 'local-admin']}
                      docHref="/docs/multi-card-authentication-studio#multi-card-login-experience"
                      testId="card-icon-preset-help"
                    />
                </div>
                  <div className="auth-editor-input-group">
                    <select
                      id="card-icon-preset"
                      className="auth-editor-select"
                      value={iconPreset}
                      onChange={(e) => {
                        setIconPreset(e.target.value);
                      }}
                      disabled={isSubmitting}
                    >
                      <option value="shield">Shield</option>
                      <option value="key">Key</option>
                      <option value="lock">Lock</option>
                      <option value="globe">Globe</option>
                      <option value="google">Google</option>
                      <option value="github">GitHub</option>
                      <option value="active-directory">Active Directory</option>
                      <option value="ldap">LDAP</option>
                      <option value="local-admin">Local Administrator</option>
                    </select>
                    <span className="auth-card-icon-preview" aria-hidden="true">
                      {renderAuthIcon(iconPreset, 20)}
                    </span>
                  </div>
                </div>

                <div className="auth-editor-prop-row">
                  <div className="auth-editor-label">
                  <label htmlFor="card-auto-provision">Auto-provision Users</label>
                  <FieldHelpHint
                    title="Auto-provision Users" summary="Automatically provision local accounts upon first successful authentication if domain policies match." defaultValue="Checked (Enabled)" docHref="/docs/multi-card-authentication-studio#step-by-step-guide-configuring-google-and-keycloak-oidc" testId="card-auto-provision-help"
                  />
                </div>
                  <input
                    id="card-auto-provision"
                    type="checkbox"
                    checked={autoProvisionUsers}
                    onChange={(e) => {
                      setAutoProvisionUsers(e.target.checked);
                    }}
                    disabled={isSubmitting}
                  />
                </div>

                <div className="auth-editor-prop-row">
                  <div className="auth-editor-label">
                  <label htmlFor="card-email-domains">Allowed Email Domains</label>
                  <FieldHelpHint
                      title="Allowed Email Domains"
                      summary="Comma-separated email domain allowlist. Restricts logins to verified corporate domains."
                      example="corp.example.com, partner.com"
                      docHref="/docs/multi-card-authentication-studio#step-by-step-guide-configuring-google-and-keycloak-oidc"
                      testId="card-email-domains-help"
                    />
                </div>
                  <input
                    id="card-email-domains"
                    type="text"
                    className="auth-editor-input"
                    value={allowedEmailDomains}
                    onChange={(e) => {
                      setAllowedEmailDomains(e.target.value);
                    }}
                    disabled={isSubmitting}
                    placeholder="e.g. corp.example.com, example.org"
                  />
                </div>

                <div className="auth-editor-prop-row">
                  <div className="auth-editor-label">
                  <label htmlFor="card-access-policy">Access Policy</label>
                  <FieldHelpHint
                      title="Access Policy"
                      summary="Default access level assigned to authenticated accounts."
                      defaultValue="any_user"
                      validValues={[
                        { label: 'any_user', description: 'Any authenticated user in domain/directory receives workspace membership.' },
                        { label: 'restricted', description: 'Access restricted strictly to users matching user/admin allowlists or groups.' },
                      ]}
                      docHref="/docs/multi-card-authentication-studio#studio-controls-and-capabilities"
                      testId="card-access-policy-help"
                    />
                </div>
                  <select
                    id="card-access-policy"
                    className="auth-editor-select"
                    value={accessPolicyMode}
                    onChange={(e) => {
                      setAccessPolicyMode(e.target.value as 'any_user' | 'restricted');
                    }}
                    disabled={isSubmitting}
                  >
                    <option value="any_user">Any User in Domain/Directory (Auto-provisions Member)</option>
                    <option value="restricted">Restricted by User/Admin Allowlist</option>
                  </select>
                </div>

                {accessPolicyMode === 'restricted' ? (
                  <div>
                    <div className="auth-editor-prop-row">
                      <div className="auth-editor-label">
                  <label htmlFor="card-admin-allowlist">Admin Allowlist</label>
                  <FieldHelpHint
                    title="Admin Allowlist" summary="Comma-separated emails automatically assigned Server Administrator roles upon sign-in." example="admin@corp.example.com, secops@corp.example.com" docHref="/docs/multi-card-authentication-studio#studio-controls-and-capabilities" testId="card-admin-allowlist-help"
                  />
                </div>
                      <input
                        id="card-admin-allowlist"
                        type="text"
                        className="auth-editor-input"
                        value={adminAllowlist}
                        onChange={(e) => {
                          setAdminAllowlist(e.target.value);
                        }}
                        disabled={isSubmitting}
                        placeholder="e.g. alice@corp.com, admin-user"
                      />
                    </div>
                    <div className="auth-field-helper">
                      Users matching this list receive SERVER_ADMIN automatically.
                    </div>

                    <div className="auth-editor-prop-row">
                      <div className="auth-editor-label">
                  <label htmlFor="card-user-allowlist">User Allowlist</label>
                  <FieldHelpHint
                    title="User Allowlist" summary="Explicit allowlist of permitted emails when Access Policy is set to restricted." docHref="/docs/multi-card-authentication-studio#studio-controls-and-capabilities" testId="card-user-allowlist-help"
                  />
                </div>
                      <input
                        id="card-user-allowlist"
                        type="text"
                        className="auth-editor-input"
                        value={userAllowlist}
                        onChange={(e) => {
                          setUserAllowlist(e.target.value);
                        }}
                        disabled={isSubmitting}
                        placeholder="e.g. bob@corp.com, carol@corp.com"
                      />
                    </div>
                    <div className="auth-field-helper">
                      Users matching this list receive WORKSPACE_MEMBER automatically.
                    </div>

                    {providerKind === 'LDAP' ? (
                      <div>
                        <div className="auth-editor-prop-row">
                          <div className="auth-editor-label">
                  <label htmlFor="card-admin-groups">Admin Groups</label>
                  <FieldHelpHint
                    title="Admin Groups" summary="IdP or directory group claims granting Server Administrator rights upon authentication." example="DevOpsAdmins, SecurityEngineers" docHref="/docs/multi-card-authentication-studio#studio-controls-and-capabilities" testId="card-admin-groups-help"
                  />
                </div>
                          <input
                            id="card-admin-groups"
                            type="text"
                            className="auth-editor-input"
                            value={adminGroups}
                            onChange={(e) => {
                              setAdminGroups(e.target.value);
                            }}
                            disabled={isSubmitting}
                            placeholder="e.g. Domain Admins, Enterprise Admins"
                          />
                        </div>
                        <div className="auth-field-helper">
                          Members of these groups receive SERVER_ADMIN automatically.
                        </div>

                        <div className="auth-editor-prop-row">
                          <div className="auth-editor-label">
                  <label htmlFor="card-user-groups">User Groups</label>
                  <FieldHelpHint
                    title="User Groups" summary="IdP or directory group claims granting standard user access when Access Policy is restricted." docHref="/docs/multi-card-authentication-studio#studio-controls-and-capabilities" testId="card-user-groups-help"
                  />
                </div>
                          <input
                            id="card-user-groups"
                            type="text"
                            className="auth-editor-input"
                            value={userGroups}
                            onChange={(e) => {
                              setUserGroups(e.target.value);
                            }}
                            disabled={isSubmitting}
                            placeholder="e.g. Engineering, Product, Domain Users"
                          />
                        </div>
                        <div className="auth-field-helper">
                          Members of these groups receive WORKSPACE_MEMBER automatically.
                        </div>
                      </div>
                    ) : null}
                  </div>
                ) : null}

                {/* Provider specific optional fields */}
                {providerKind === 'OIDC' || providerKind === 'OAUTH2' ? (
                  <div>
                    {/* Google OAuth JSON Importer Section (KB-AUTH-JSON) */}
                    <div className="auth-google-json-section" data-testid="google-json-import-section">
                      <div className="auth-google-json-header">
                        <span className="auth-google-json-title">
                          <Google size={14} />
                          <span>Google OAuth Client Secret JSON (client_secret_*.json)</span>
                        </span>
                        <button
                          type="button"
                          className="auth-btn-secondary"
                          data-testid="google-json-paste-toggle"
                          aria-expanded={googleJsonPasteOpen}
                          onClick={() => {
                            setGoogleJsonPasteOpen(!googleJsonPasteOpen);
                          }}
                        >
                          {googleJsonPasteOpen ? 'Hide Paste' : 'Paste JSON'}
                        </button>
                      </div>

                      {googleJsonError && (
                        <div className="auth-editor-error" role="alert" id="google-json-error-msg" data-testid="google-json-error">
                          {googleJsonError}
                        </div>
                      )}

                      {/* Drag-and-drop & File Upload Button */}
                      <div
                        className={`auth-google-json-dropzone ${isDraggingOver ? 'auth-google-json-dropzone--active' : ''}`}
                        data-testid="google-json-dropzone"
                        onDragOver={(e) => {
                          e.preventDefault();
                          setIsDraggingOver(true);
                        }}
                        onDragLeave={() => {
                          setIsDraggingOver(false);
                        }}
                        onDrop={(e) => {
                          e.preventDefault();
                          setIsDraggingOver(false);
                          const file = e.dataTransfer.files[0];
                          if (file) {
                            const reader = new FileReader();
                            reader.onload = (ev) => {
                              const text = ev.target?.result;
                              if (typeof text === 'string') {
                                processGoogleJsonContent(text);
                              }
                            };
                            reader.readAsText(file);
                          }
                        }}
                      >
                        <p>Drag and drop <code>client_secret_*.json</code> here, or</p>
                        <input
                          id="card-google-json-file"
                          ref={fileInputRef}
                          type="file"
                          accept=".json,application/json"
                          className="auth-hidden-file-input"
                          aria-label="Upload Google credentials JSON file"
                          aria-invalid={Boolean(googleJsonError)}
                          aria-describedby={googleJsonError ? 'google-json-error-msg' : undefined}
                          onChange={(e) => {
                            const file = e.target.files?.[0];
                            if (file) {
                              const reader = new FileReader();
                              reader.onload = (ev) => {
                                const text = ev.target?.result;
                                if (typeof text === 'string') {
                                  processGoogleJsonContent(text);
                                }
                              };
                              reader.readAsText(file);
                            }
                          }}
                        />
                        <button
                          type="button"
                          className="auth-btn-secondary auth-google-json-upload-btn"
                          data-testid="google-json-upload-btn"
                          onClick={() => {
                            fileInputRef.current?.click();
                          }}
                        >
                          Upload JSON File
                        </button>
                      </div>

                      {/* Paste JSON Disclosure */}
                      {googleJsonPasteOpen && (
                        <div className="auth-google-json-paste-box">
                          <textarea
                            className="auth-google-json-textarea"
                            placeholder="Paste full Google Cloud Console web client JSON here..."
                            value={googleJsonPasteText}
                            onChange={(e) => {
                              setGoogleJsonPasteText(e.target.value);
                            }}
                            aria-label="Paste Google Cloud Console client JSON"
                            aria-invalid={Boolean(googleJsonError)}
                            aria-describedby={googleJsonError ? 'google-json-error-msg' : undefined}
                          />
                          <button
                            type="button"
                            className="auth-studio-add-btn"
                            data-testid="google-json-apply-btn"
                            onClick={() => {
                              processGoogleJsonContent(googleJsonPasteText);
                            }}
                          >
                            Apply Google JSON
                          </button>
                        </div>
                      )}

                      {/* Status announcement and redirect URI match feedback */}
                      {googleJsonPreview && (
                        googleJsonPreview.callback_uri_matched ? (
                          <div
                            role="status"
                            aria-live="polite"
                            className="auth-google-json-status auth-google-json-status--ok"
                            data-testid="google-json-redirect-ok"
                          >
                            <span>✓ Authorized Redirect URI matched in uploaded Google client configuration.</span>
                          </div>
                        ) : (
                          <div
                            role="status"
                            aria-live="polite"
                            className="auth-google-json-status auth-google-json-status--warning"
                            data-testid="google-json-redirect-warning"
                          >
                            <strong>⚠️ Authorized Redirect URI mismatch</strong>
                            <span>
                              Expected: <code>{googleJsonPreview.expected_callback_uri}</code>
                            </span>
                            <div className="auth-google-json-actions">
                              <button
                                type="button"
                                className="auth-btn-secondary"
                                onClick={() => {
                                  if (googleJsonPreview.expected_callback_uri) {
                                    void navigator.clipboard.writeText(googleJsonPreview.expected_callback_uri);
                                  }
                                }}
                              >
                                Copy Expected Callback URL
                              </button>
                            </div>
                            {googleJsonPreview.redirect_uris.length > 0 && (
                              <details className="auth-google-json-details">
                                <summary className="auth-google-json-summary">
                                  URIs found in Google JSON ({googleJsonPreview.redirect_uris.length})
                                </summary>
                                <ul className="auth-google-json-uris-list">
                                  {googleJsonPreview.redirect_uris.map((uri, idx) => (
                                    <li key={idx}>{uri}</li>
                                  ))}
                                </ul>
                              </details>
                            )}
                          </div>
                        )
                      )}
                    </div>

                    <div className="auth-editor-prop-row">
                      <div className="auth-editor-label">
                  <label htmlFor="card-scopes">Scopes</label>
                  <FieldHelpHint
                          title="Scopes"
                          summary="OAuth 2.0 / OIDC scopes requested during authorization. Comma-separated."
                          defaultValue="openid, email, profile"
                          example="openid, email, profile"
                          docHref="/docs/multi-card-authentication-studio#step-by-step-guide-configuring-google-and-keycloak-oidc"
                          testId="card-scopes-help"
                        />
                </div>
                      <input
                        id="card-scopes"
                        type="text"
                        className="auth-editor-input"
                        value={scopes}
                        onChange={(e) => {
                          setScopes(e.target.value);
                        }}
                        disabled={isSubmitting}
                        placeholder="openid, profile, email"
                      />
                    </div>

                    <div className="auth-editor-prop-row">
                      <div className="auth-editor-label">
                  <label htmlFor="card-token-auth">Token Auth Method</label>
                  <FieldHelpHint
                    title="Token Auth Method" summary="Authentication method used to authenticate client against the token endpoint." defaultValue="client_secret_basic" validValues={[
                      { label: 'client_secret_basic', description: 'HTTP Basic authorization header with Client ID and Client Secret.' },
                      { label: 'private_key_jwt', description: 'Asymmetric cryptographic client assertion signed by private key.' },
                    ]} docHref="/docs/multi-card-authentication-studio#openid-connect-and-google-oauth-sso" testId="card-token-auth-help"
                  />
                </div>
                      <select
                        id="card-token-auth"
                        className="auth-editor-select"
                        value={tokenAuthMethod}
                        onChange={(e) => {
                          setTokenAuthMethod(
                            e.target.value as 'client_secret_basic' | 'private_key_jwt',
                          );
                        }}
                        disabled={isSubmitting}
                      >
                        <option value="client_secret_basic">client_secret_basic</option>
                        <option value="private_key_jwt">private_key_jwt (Asymmetric)</option>
                      </select>
                    </div>
                  </div>
                ) : providerKind === 'LDAP' ? (
                  <div>
                    <div className="auth-editor-prop-row">
                      <div className="auth-editor-label">
                  <label htmlFor="card-starttls">StartTLS</label>
                  <FieldHelpHint
                    title="StartTLS" summary="Enforces TLS upgrade negotiation on port 389 connections." defaultValue="Unchecked (Disabled)" docHref="/docs/multi-card-authentication-studio#active-directory-and-ldaps-integration" testId="card-starttls-help"
                  />
                </div>
                      <input
                        id="card-starttls"
                        type="checkbox"
                        checked={startTls}
                        onChange={(e) => {
                          setStartTls(e.target.checked);
                        }}
                        disabled={
                          isSubmitting || serverUrl.trim().toLowerCase().startsWith('ldap://')
                        }
                      />
                    </div>

                    <div className="auth-editor-prop-row">
                      <div className="auth-editor-label">
                  <label htmlFor="card-user-filter">User Filter</label>
                  <FieldHelpHint
                    title="User Filter" summary="LDAP search query template to locate the authenticating user ({username} placeholder)." defaultValue="(&(objectClass=user)(sAMAccountName={username}))" docHref="/docs/multi-card-authentication-studio#active-directory-and-ldaps-integration" testId="card-user-filter-help"
                  />
                </div>
                      <input
                        id="card-user-filter"
                        type="text"
                        className="auth-editor-input"
                        value={userFilter}
                        onChange={(e) => {
                          setUserFilter(e.target.value);
                        }}
                        disabled={isSubmitting}
                        placeholder="(&(objectClass=person)(uid={username}))"
                      />
                    </div>

                    <div className="auth-editor-prop-row">
                      <div className="auth-editor-label">
                  <label htmlFor="card-subject-attr">Subject Attribute</label>
                  <FieldHelpHint
                    title="Subject Attribute" summary="Directory attribute containing the immutable unique identifier for the user." defaultValue="objectGUID (Active Directory) or entryUUID (OpenLDAP)" docHref="/docs/multi-card-authentication-studio#active-directory-and-ldaps-integration" testId="card-subject-attr-help"
                  />
                </div>
                      <input
                        id="card-subject-attr"
                        type="text"
                        className="auth-editor-input"
                        value={subjectAttribute}
                        onChange={(e) => {
                          setSubjectAttribute(e.target.value);
                        }}
                        disabled={isSubmitting}
                        placeholder="objectGUID (AD) or entryUUID (OpenLDAP)"
                      />
                    </div>

                    <div className="auth-editor-prop-row">
                      <div className="auth-editor-label">
                  <label htmlFor="card-email-attr">Email Attribute</label>
                  <FieldHelpHint
                          title="Email Attribute"
                          summary="Directory attribute containing user's primary email address."
                          defaultValue="mail"
                          docHref="/docs/multi-card-authentication-studio#active-directory-and-ldaps-integration"
                          testId="card-email-attr-help"
                        />
                </div>
                      <input
                        id="card-email-attr"
                        type="text"
                        className="auth-editor-input"
                        value={emailAttribute}
                        onChange={(e) => {
                          setEmailAttribute(e.target.value);
                        }}
                        disabled={isSubmitting}
                        placeholder="mail"
                      />
                    </div>

                    <div className="auth-editor-prop-row">
                      <div className="auth-editor-label">
                  <label htmlFor="card-display-attr">Full Name Attribute</label>
                  <FieldHelpHint
                          title="Full Name Attribute"
                          summary="Directory attribute containing user's display name."
                          defaultValue="displayName (Active Directory) or cn (OpenLDAP)"
                          docHref="/docs/multi-card-authentication-studio#active-directory-and-ldaps-integration"
                          testId="card-display-attr-help"
                        />
                </div>
                      <input
                        id="card-display-attr"
                        type="text"
                        className="auth-editor-input"
                        value={displayNameAttribute}
                        onChange={(e) => {
                          setDisplayNameAttribute(e.target.value);
                        }}
                        disabled={isSubmitting}
                        placeholder="displayName (AD) or cn (OpenLDAP)"
                      />
                    </div>

                    <div className="auth-editor-prop-row">
                      <div className="auth-editor-label">
                  <label htmlFor="card-spki-pin">SPKI SHA-256 Pin</label>
                  <FieldHelpHint
                          title="SPKI SHA-256 Pin"
                          summary="64-character SHA-256 hex digest of the server Subject Public Key Info for certificate pinning."
                          example="e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
                          docHref="/docs/multi-card-authentication-studio#active-directory-and-ldaps-integration"
                          testId="card-spki-pin-help"
                        />
                </div>
                      <input
                        id="card-spki-pin"
                        type="text"
                        className="auth-editor-input"
                        aria-invalid={Boolean(fieldErrors.spkiPin)}
                        aria-describedby={fieldErrors.spkiPin ? 'card-spki-pin-error' : undefined}
                        value={spkiPin}
                        onChange={(e) => {
                          setSpkiPin(e.target.value);
                        }}
                        disabled={isSubmitting}
                        placeholder="64-character hex digest"
                        maxLength={64}
                      />
                    </div>
                    {fieldErrors.spkiPin ? (
                      <div className="auth-editor-error" id="card-spki-pin-error" role="alert">{fieldErrors.spkiPin}</div>
                    ) : null}

                    <div className="auth-editor-prop-row">
                      <div className="auth-editor-label">
                  <label htmlFor="card-ca-pem">CA Certificate PEM</label>
                  <FieldHelpHint
                          title="CA Certificate PEM"
                          summary="Custom PEM-encoded root or intermediate Certificate Authority certificate."
                          example="-----BEGIN CERTIFICATE-----
...
-----END CERTIFICATE-----"
                          docHref="/docs/multi-card-authentication-studio#active-directory-and-ldaps-integration"
                          testId="card-ca-pem-help"
                        />
                </div>
                      <textarea
                        id="card-ca-pem"
                        className="auth-editor-textarea"
                        aria-invalid={Boolean(fieldErrors.caPem)}
                        aria-describedby={fieldErrors.caPem ? 'card-ca-pem-error' : undefined}
                        value={caPem}
                        onChange={(e) => {
                          setCaPem(e.target.value);
                        }}
                        disabled={isSubmitting}
                        placeholder="-----BEGIN CERTIFICATE----- ... -----END CERTIFICATE-----"
                        rows={3}
                      />
                    </div>
                    {fieldErrors.caPem ? (
                      <div className="auth-editor-error" id="card-ca-pem-error" role="alert">{fieldErrors.caPem}</div>
                    ) : null}
                  </div>
                ) : null}
              </AdvancedSection>
            </>
        )}

          {handshakeResult && (
            <div
              className={`auth-drawer-handshake-result ${
                handshakeResult.status === 'healthy'
                  ? 'auth-health-chip--healthy'
                  : handshakeResult.status === 'unverified'
                    ? 'auth-health-chip--unverified'
                    : 'auth-health-chip--failed'
              }`}
              data-testid="drawer-handshake-result"
              role="status"
            >
              <span>{handshakeResult.status === 'healthy' ? 'HEALTHY' : 'FAILED'}: {handshakeResult.message}</span>
            </div>
          )}

          <div className="auth-editor-actions">
            <div className="auth-editor-actions-left kb-drawer-footer-actions-left">
              <button
                type="button"
                className="auth-btn-secondary"
                onClick={() => { void handleTestHandshake(); }}
                disabled={isSubmitting || isTestingHandshake}
                data-testid="drawer-test-handshake-btn"
              >
                {isTestingHandshake ? 'Testing Handshake...' : 'Test Handshake'}
              </button>
            </div>
            <div className="auth-editor-actions-right kb-drawer-footer-actions-right">
              <button
                type="button"
                className="auth-btn-secondary"
                onClick={handleClose}
                disabled={isSubmitting}
              >
                Cancel
              </button>
              <button
                type="submit"
                className="auth-studio-add-btn"
                disabled={isSubmitting}
                data-testid="drawer-save-btn"
              >
                {isSubmitting ? 'Saving...' : isEdit ? 'Save Changes' : 'Create Card'}
              </button>
            </div>
          </div>
        </form>
      </div>
    </div>
  );
}
