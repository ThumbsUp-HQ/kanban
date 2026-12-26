// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import { ApiProblem } from '../../api/problem';
import { sanitizeDocSectionHref, type DocSectionHref } from '../../features/docs-center/docsService';

export interface ErrorHelpEntry {
  code: string;
  title: string;
  summary: string;
  remediation: string;
  docHref: DocSectionHref;
  isAal2StepUp: boolean;
}

export const ERROR_HELP_CATALOG: Record<string, ErrorHelpEntry> = {
  AAL2_STALE: {
    code: 'AAL2_STALE',
    title: '2FA Verification Window Expired (AAL2 Stale)',
    summary:
      'Authenticator Assurance Level 2 (AAL2) is our 15-minute (900-second) Multi-Factor Authentication security window for administrative and sensitive actions. The numbers (e.g. 64520s > 900s) mean your last 2FA check was 64,520 seconds (~18 hours) ago, exceeding the 900-second (15-minute) limit.',
    remediation:
      'Click "Verify 2FA Now" to re-verify with your Passkey or TOTP Authenticator app, or re-authenticate from Personal Settings.',
    docHref: '/docs/multi-card-authentication-studio#aal2-step-up',
    isAal2StepUp: true,
  },
  AAL2_REQUIRED: {
    code: 'AAL2_REQUIRED',
    title: 'Multi-Factor Authentication Required (AAL2)',
    summary:
      'This administrative or security-sensitive action requires an active Authenticator Assurance Level 2 (2FA) session verified within the last 15 minutes (900s).',
    remediation:
      'Click "Verify 2FA Now" to complete Passkey or TOTP step-up verification.',
    docHref: '/docs/multi-card-authentication-studio#aal2-step-up',
    isAal2StepUp: true,
  },
  MFA_ENROLLMENT_REQUIRED: {
    code: 'MFA_ENROLLMENT_REQUIRED',
    title: 'MFA Enrollment Required',
    summary:
      'Administrators must enroll a Passkey (WebAuthn) or TOTP Authenticator app before accessing administrative studios.',
    remediation:
      'Navigate to Personal Settings to enroll your first security key or authenticator app.',
    docHref: '/docs/multi-card-authentication-studio#mfa-enrollment',
    isAal2StepUp: false,
  },
  AUTHENTICATION_REQUIRED: {
    code: 'AUTHENTICATION_REQUIRED',
    title: 'Authentication Required',
    summary: 'Your session is missing or has expired.',
    remediation: 'Please log in again to renew your session credentials.',
    docHref: '/docs/multi-card-authentication-studio#multi-card-login-experience',
    isAal2StepUp: false,
  },
  FORBIDDEN: {
    code: 'FORBIDDEN',
    title: 'Access Denied (Forbidden)',
    summary: 'Your account role or token lacks permission for this operation.',
    remediation:
      'Request role elevation or appropriate permissions from your workspace administrator.',
    docHref: '/docs/role-and-permission-matrix#master-capability-matrix',
    isAal2StepUp: false,
  },
  INSUFFICIENT_SCOPE: {
    code: 'INSUFFICIENT_SCOPE',
    title: 'Insufficient Scope Tier',
    summary: 'The active token or session lacks the required OAuth/MCP scope tier.',
    remediation:
      'Verify the API key or OAuth grant has been granted the required scope tier in MCP Access Studio.',
    docHref: '/docs/three-surface-mcp-server-architecture#scope-tiers',
    isAal2StepUp: false,
  },
  INSUFFICIENT_CAPABILITY: {
    code: 'INSUFFICIENT_CAPABILITY',
    title: 'Insufficient Capability',
    summary:
      'Your effective role or capability bitmask does not include the required capability.',
    remediation:
      'Contact your project administrator to update your project role assignments.',
    docHref: '/docs/role-and-permission-matrix#capability-bitmask-and-deny-precedence',
    isAal2StepUp: false,
  },
  KEY_SCOPE_VIOLATION: {
    code: 'KEY_SCOPE_VIOLATION',
    title: 'MCP Key Scope Violation',
    summary:
      'The MCP access key is restricted to a narrower project or workspace scope.',
    remediation:
      'Mint a new access key with broader scope in MCP Access Studio or use a key authorized for this target project.',
    docHref: '/docs/three-surface-mcp-server-architecture#scope-tiers',
    isAal2StepUp: false,
  },
  LOCKOUT_PREVENTED: {
    code: 'LOCKOUT_PREVENTED',
    title: 'Lockout Prevention Safeguard',
    summary:
      'Cannot disable or delete the last active administrator authentication card.',
    remediation:
      'Ensure at least one other active admin auth card or account exists before removing this card.',
    docHref: '/docs/multi-card-authentication-studio#lockout-prevention',
    isAal2StepUp: false,
  },
  WEBAUTHN_ORIGIN_NOT_ALLOWED: {
    code: 'WEBAUTHN_ORIGIN_NOT_ALLOWED',
    title: 'WebAuthn Origin Not Allowed',
    summary:
      'Passkey operations from this domain are blocked because the origin is not in the authorized allowlist or Multi-Origin Passkey Policy is set to Deny.',
    remediation:
      'Open Admin Auth Studio -> Multi-Origin Passkey Policy (or Admin Diagnostics) as a Server Admin to switch the policy to Allow and whitelist this https:// origin.',
    docHref: '/docs/multi-card-authentication-studio#webauthn-multi-origin-rp-id',
    isAal2StepUp: false,
  },
  HARD_WIP_LIMIT_EXCEEDED: {
    code: 'HARD_WIP_LIMIT_EXCEEDED',
    title: 'Work-In-Progress (WIP) Limit Exceeded',
    summary: 'The target column has reached its Hard Work-In-Progress (WIP) limit.',
    remediation:
      'Move existing work items to Done or another column, or adjust column WIP limits in Project Settings.',
    docHref: '/docs/enterprise-whitespace-and-kanban-board#workflow-states-and-wip-limits',
    isAal2StepUp: false,
  },
  GATE_TIMEOUT: {
    code: 'GATE_TIMEOUT',
    title: 'Workflow Transition Gate Timeout',
    summary:
      'A synchronous workflow validator or transition gate exceeded its execution timeout.',
    remediation:
      'Check external webhook or custom validator script latency and retry.',
    docHref: '/docs/scripted-workflows-and-transition-helpers#failure-policies',
    isAal2StepUp: false,
  },
  SCRIPT_RECURSION_BLOCKED: {
    code: 'SCRIPT_RECURSION_BLOCKED',
    title: 'Script Recursion Guard Triggered',
    summary:
      'Re-entrant script call to test-execute or dry-run was blocked by recursion guard.',
    remediation:
      'Ensure custom fields or workflow scripts do not invoke nested dry-run execution.',
    docHref: '/docs/custom-scripts-and-json-security-architecture#re-entrancy-and-recursion-blocking',
    isAal2StepUp: false,
  },
  INVALID_UTF8_SURROGATE: {
    code: 'INVALID_UTF8_SURROGATE',
    title: 'Invalid UTF-8 Surrogate Code Point',
    summary:
      'Payload contains invalid UTF-16 lone surrogate code points (0xD800-0xDFFF).',
    remediation:
      'Cleanse raw pasted text or binary strings of lone surrogates before submitting.',
    docHref: '/docs/canonical-markdown-and-safe-media-pipeline#unicode-lone-surrogate-rejection',
    isAal2StepUp: false,
  },
  JSON_DEPTH_EXCEEDED: {
    code: 'JSON_DEPTH_EXCEEDED',
    title: 'JSON Nesting Depth Limit Exceeded',
    summary: 'JSON payload nesting depth exceeds the 32-level security limit.',
    remediation:
      'Flatten nested structures before submitting custom field values or API bodies.',
    docHref: '/docs/custom-scripts-and-json-security-architecture#non-recursive-iterative-structural-validation',
    isAal2StepUp: false,
  },
  JSON_KEYS_EXCEEDED: {
    code: 'JSON_KEYS_EXCEEDED',
    title: 'JSON Key Count Limit Exceeded',
    summary: 'JSON payload object key count exceeds the 5,000-key limit.',
    remediation:
      'Split large JSON dictionary payloads into smaller batches or files.',
    docHref: '/docs/custom-scripts-and-json-security-architecture#non-recursive-iterative-structural-validation',
    isAal2StepUp: false,
  },
  PAYLOAD_TOO_LARGE: {
    code: 'PAYLOAD_TOO_LARGE',
    title: 'Payload Too Large',
    summary: 'Request body exceeds the maximum allowed payload size limit.',
    remediation:
      'Reduce attachment size or payload body content before retrying.',
    docHref: '/docs/custom-scripts-and-json-security-architecture#streaming-body-size-caps',
    isAal2StepUp: false,
  },
  BLAST_RADIUS_CHANGED: {
    code: 'BLAST_RADIUS_CHANGED',
    title: 'Entity Blast Radius Changed',
    summary:
      'The entity graph changed since the deletion preview was computed.',
    remediation:
      'Re-run preview to inspect updated blast radius and confirm deletion.',
    docHref: '/docs/ticket-screen-and-work-item-features#blast-radius-deletion-warning-modal',
    isAal2StepUp: false,
  },
  MANIFEST_MISMATCH: {
    code: 'MANIFEST_MISMATCH',
    title: 'Definition Manifest Mismatch',
    summary:
      'The custom field manifest SHA-256 changed since opening.',
    remediation:
      'Reload the definition to review recent changes before approving.',
    docHref: '/docs/admin-custom-scripted-fields-and-sandbox#cryptographic-signature-integrity-requirements',
    isAal2StepUp: false,
  },
  UNKNOWN_SECURITY_LEMMA: {
    code: 'UNKNOWN_SECURITY_LEMMA',
    title: 'Unknown Security Lemma Identifier',
    summary:
      'The requested lemma_id is not registered in the active 4-tier QF_BV security lemma catalog.',
    remediation:
      'Select a valid lemma identifier from Admin Diagnostics -> Security Lemmas or GET /api/v1/admin/security/lemmas and retry.',
    docHref: '/docs/admin-diagnostics-and-link-inspector-studio#operational-runbooks-inspections-and-remediation',
    isAal2StepUp: false,
  },
  INVALID_PROOF_RECEIPT: {
    code: 'INVALID_PROOF_RECEIPT',
    title: 'Invalid Security Lemma Proof Receipt',
    summary:
      'The supplied proof receipt filter or kb-lemma-receipt/v1 payload failed schema, digest, or catalog validation.',
    remediation:
      'Use a valid proof verdict filter (PROVEN, COUNTEREXAMPLE, STALE_DEPENDENCY, VACUOUS_ASSUMPTIONS, COMPLEXITY_BUDGET_EXCEEDED, UNVERIFIED) and an untampered receipt.',
    docHref: '/docs/zero-trust-security-and-access-visibility#effective-resource-access-era-evaluation',
    isAal2StepUp: false,
  },
  LEMMA_PROOF_FAILED: {
    code: 'LEMMA_PROOF_FAILED',
    title: 'Formal Security Lemma Verification Failed',
    summary:
      'One or more QF_BV security lemmas, DRT runtime oracles, or PostgreSQL RLS catalog probes reported a counterexample or stale dependency.',
    remediation:
      'Open Admin Diagnostics -> Security Lemmas to inspect the failing lemma witness or RLS catalog mismatch before proceeding.',
    docHref: '/docs/zero-trust-security-and-access-visibility#effective-resource-access-era-evaluation',
    isAal2StepUp: false,
  },
  DELEGATION_ATTENUATION_VIOLATION: {
    code: 'DELEGATION_ATTENUATION_VIOLATION',
    title: 'Agent Delegation Attenuation Violation',
    summary:
      'An agent delegation hop attempted to widen capabilities, scope, tool allowlists, or TTL beyond its parent credential.',
    remediation:
      'Ensure child ephemeral tokens strictly narrow parent capabilities, project allowlists, tool scopes, and remaining invocation budgets.',
    docHref: '/docs/zero-trust-security-and-access-visibility#effective-resource-access-era-evaluation',
    isAal2StepUp: false,
  },
  VALIDATION_FAILED: {
    code: 'VALIDATION_FAILED',
    title: 'Request Validation Error',
    summary:
      'One or more request parameters or form fields failed schema validation.',
    remediation:
      'Check the highlighted fields for format errors, missing values, or range violations.',
    docHref: '/docs/rest-api-architecture-and-openapi-guide#consistent-rfc-7807-error-responses',
    isAal2StepUp: false,
  },
  VALIDATION_ERROR: {
    code: 'VALIDATION_ERROR',
    title: 'Validation Error',
    summary: 'Request payload failed validation constraints.',
    remediation:
      'Check parameter types and constraints and correct offending values.',
    docHref: '/docs/rest-api-architecture-and-openapi-guide#consistent-rfc-7807-error-responses',
    isAal2StepUp: false,
  },
  RATE_LIMITED: {
    code: 'RATE_LIMITED',
    title: 'Rate Limit Exceeded',
    summary: 'Too many requests in the current window.',
    remediation: 'Please wait a moment before retrying the operation.',
    docHref: '/docs/zero-trust-security-and-access-visibility#stride-threat-mitigation-matrix',
    isAal2StepUp: false,
  },
  NOT_FOUND: {
    code: 'NOT_FOUND',
    title: 'Resource Not Found',
    summary:
      'The requested resource was not found or you do not have access to view it.',
    remediation:
      'Verify the URL or identifier. If the object exists, ensure your account has read access.',
    docHref: '/docs/zero-trust-security-and-access-visibility#anti-enumeration-and-timing-defense',
    isAal2StepUp: false,
  },
};

export const DEFAULT_ERROR_HELP: ErrorHelpEntry = {
  code: 'UNKNOWN_ERROR',
  title: 'Application Diagnostic Error',
  summary: 'Review the error details and open the platform documentation for troubleshooting steps.',
  remediation:
    'Consult platform logs in Admin Diagnostics Studio or contact your system administrator.',
  docHref: '/docs/admin-diagnostics-and-link-inspector-studio#operational-runbooks-inspections-and-remediation',
  isAal2StepUp: false,
};

function catalogEntry(key: string): ErrorHelpEntry {
  return ERROR_HELP_CATALOG[key] ?? DEFAULT_ERROR_HELP;
}

function applyOverrides(base: ErrorHelpEntry, errorOrMessage: unknown, codeOverride?: string): ErrorHelpEntry {
  if (typeof errorOrMessage === 'string') {
    return {
      ...base,
      code: codeOverride ?? base.code,
    };
  }
  const isProb = errorOrMessage instanceof ApiProblem;
  const probHref = isProb ? errorOrMessage.docHref : undefined;
  return {
    ...base,
    code: codeOverride ?? base.code,
    summary: isProb && errorOrMessage.helpSummary ? errorOrMessage.helpSummary : base.summary,
    docHref: sanitizeDocSectionHref(probHref) ?? base.docHref,
  };
}

function extractMessage(errorOrMessage: unknown): string {
  if (typeof errorOrMessage === 'string') {
    return errorOrMessage;
  }
  if (errorOrMessage instanceof Error) {
    return errorOrMessage.message;
  }
  if (errorOrMessage !== null && typeof errorOrMessage === 'object') {
    const obj = errorOrMessage as Record<string, unknown>;
    const candidate = obj.message ?? obj.detail ?? obj.title;
    return typeof candidate === 'string' ? candidate : '';
  }
  return '';
}

function extractCode(errorOrMessage: unknown, explicitCode?: string): string | undefined {
  if (explicitCode && explicitCode.trim() !== '') {
    return explicitCode.trim();
  }
  if (errorOrMessage instanceof ApiProblem) {
    return errorOrMessage.code;
  }
  if (errorOrMessage !== null && typeof errorOrMessage === 'object') {
    const rawCode = (errorOrMessage as Record<string, unknown>).code;
    if (typeof rawCode === 'string' && rawCode.trim() !== '') {
      return rawCode.trim();
    }
  }
  return undefined;
}

const PATTERN_RULES: readonly [RegExp, string][] = [
  [/aal2 verification is stale|aal2.*stale|900s\b/i, 'AAL2_STALE'],
  [/aal2.*required|multi-factor.*required|second-factor.*required|admin.*2fa/i, 'AAL2_REQUIRED'],
  [/mfa.*enroll|passkey.*enroll|totp.*enroll/i, 'MFA_ENROLLMENT_REQUIRED'],
  [/unknown_security_lemma|unknown security lemma/i, 'UNKNOWN_SECURITY_LEMMA'],
  [/invalid_proof_receipt|invalid proof receipt/i, 'INVALID_PROOF_RECEIPT'],
  [/lemma_proof_failed|lemma proof failed/i, 'LEMMA_PROOF_FAILED'],
  [/delegation_attenuation_violation|attenuation violation/i, 'DELEGATION_ATTENUATION_VIOLATION'],
  [/authentication.*required|session.*missing|unauthorized|\b401\b/i, 'AUTHENTICATION_REQUIRED'],
  [/forbidden|permission.*denied|lacks.*permission|access.*denied|\b403\b/i, 'FORBIDDEN'],
  [/not.*found|\b404\b/i, 'NOT_FOUND'],
  [/scope.*violation|insufficient.*scope|scope.*tier/i, 'INSUFFICIENT_SCOPE'],
  [/lockout.*prevented|last.*active.*admin/i, 'LOCKOUT_PREVENTED'],
  [/webauthn.*origin.*not.*allowed|multi-origin.*deny|bound to a different domain/i, 'WEBAUTHN_ORIGIN_NOT_ALLOWED'],
  [/wip.*limit/i, 'HARD_WIP_LIMIT_EXCEEDED'],
  [/gate.*timeout|workflow.*timeout|validator.*timeout/i, 'GATE_TIMEOUT'],
  [/recursion|re-entrant/i, 'SCRIPT_RECURSION_BLOCKED'],
  [/utf-16|surrogate|0xd800/i, 'INVALID_UTF8_SURROGATE'],
  [/json.*depth|nesting.*depth/i, 'JSON_DEPTH_EXCEEDED'],
  [/json.*key|key.*count/i, 'JSON_KEYS_EXCEEDED'],
  [/payload.*large|entity too large|\b413\b/i, 'PAYLOAD_TOO_LARGE'],
  [/blast.*radius/i, 'BLAST_RADIUS_CHANGED'],
  [/manifest.*mismatch|definition changed/i, 'MANIFEST_MISMATCH'],
  [/validation.*failed|validation.*error|schema validation|\b422\b/i, 'VALIDATION_FAILED'],
  [/rate.*limit|too many requests|\b429\b/i, 'RATE_LIMITED'],
];

/**
 * Universal Error Help Resolver (KB-UX-ERROR-DOCS-AAL2, KAN-393).
 * Maps every error message or ApiProblem into human-readable guidance,
 * documentation links, and AAL2 step-up actions.
 */
export function resolveErrorHelp(
  errorOrMessage: unknown,
  explicitCode?: string,
): ErrorHelpEntry {
  const code = extractCode(errorOrMessage, explicitCode);
  const msg = extractMessage(errorOrMessage);

  // 1. Direct Catalog Match by Code
  const direct = code ? ERROR_HELP_CATALOG[code] : undefined;
  if (direct) {
    return applyOverrides(direct, errorOrMessage, code);
  }

  // 2. Pattern Matching on Code or Message
  const lowerMsg = `${code ?? ''} ${msg}`.toLowerCase();
  for (const [pattern, matchedKey] of PATTERN_RULES) {
    if (pattern.test(lowerMsg)) {
      return applyOverrides(catalogEntry(matchedKey), errorOrMessage, matchedKey);
    }
  }

  return applyOverrides(DEFAULT_ERROR_HELP, errorOrMessage, code ?? 'UNKNOWN_ERROR');
}
