import React, { type JSX } from 'react';
import type { AuthCard } from './authApi';
import { renderAuthIcon } from '../../components/icons/KanbanIcons';
import './auth.css';

function clampText(text: string | null | undefined, maxLen: number): string {
  if (!text) return '';
  if (text.length <= maxLen) return text;
  return text.slice(0, maxLen) + '...';
}

export interface AuthCardButtonProps {
  card: AuthCard;
  isPrimary?: boolean;
  next?: string;
  rememberMe?: boolean;
  isLdapExpanded?: boolean;
  onToggleLdap?: () => void;
  formId?: string;
}

export function AuthCardButton({
  card,
  isPrimary = false,
  next = '/',
  rememberMe = true,
  isLdapExpanded = false,
  onToggleLdap,
  formId,
}: AuthCardButtonProps): JSX.Element {
  const isLdap = card.provider_kind === 'LDAP';

  const actionPrefix = isLdap ? 'Sign in with ' : 'Continue with ';

  const clampedDisplayName = clampText(card.display_name, 80);
  const clampedSubtext = clampText(card.button_subtext, 120);

  const handleClick = () => {
    if (isLdap) {
      onToggleLdap?.();
    } else {
      const rememberParam = rememberMe ? '&remember_me=1' : '&remember_me=0';
      const targetUrl = `/api/v1/auth/cards/${encodeURIComponent(card.slug)}/start?next=${encodeURIComponent(next)}${rememberParam}`;
      window.location.assign(targetUrl);
    }
  };

  return (
    <button
      type="button"
      className="auth-card-button"
      onClick={handleClick}
      aria-expanded={isLdap ? isLdapExpanded : undefined}
      aria-controls={isLdap && isLdapExpanded ? formId : undefined}
    >
      <div className="auth-card-main-content">
        <span className="auth-card-icon" aria-hidden="true">
          {renderAuthIcon(card.icon_preset, 20)}
        </span>
        <div className="auth-card-text-wrap">
          <span className="sr-only">{actionPrefix}</span>{' '}
          <span className="auth-card-display-name" title={card.display_name}>
            {clampedDisplayName}
          </span>
          {clampedSubtext ? (
            <>
              {' '}
              <span className="auth-card-subtext" title={card.button_subtext ?? undefined}>
                {clampedSubtext}
              </span>
            </>
          ) : null}
        </div>
      </div>
      <div className="auth-card-meta">
        {isPrimary ? (
          <>
            {' '}
            <span className="auth-primary-badge">Primary</span>
          </>
        ) : null}
        {isLdap ? (
          <span className="auth-card-chevron" aria-hidden="true">
            {isLdapExpanded ? '▾' : '▸'}
          </span>
        ) : null}
      </div>
    </button>
  );
}
