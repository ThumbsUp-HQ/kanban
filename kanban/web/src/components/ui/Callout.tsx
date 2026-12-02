import type { ReactNode } from 'react';
import './Callout.css';

export type CalloutVariant = 'tip' | 'info' | 'important' | 'warning' | 'danger';

export interface CalloutProps {
  variant?: CalloutVariant;
  title?: ReactNode;
  collapsible?: boolean;
  defaultOpen?: boolean;
  compact?: boolean;
  actions?: ReactNode;
  children: ReactNode;
  className?: string;
  testId?: string;
}

const DEFAULT_TITLES: Record<CalloutVariant, string> = {
  info: 'Note',
  tip: 'Tip',
  important: 'Important',
  warning: 'Warning',
  danger: 'Caution',
};

function VariantIcon({ variant }: { variant: CalloutVariant }) {
  switch (variant) {
    case 'tip':
      return (
        <svg width="14" height="14" viewBox="0 0 16 16" fill="none" aria-hidden="true">
          <path
            d="M8 1.5a4.5 4.5 0 0 0-2.5 8.24V11.5a1 1 0 0 0 1 1h3a1 1 0 0 0 1-1V9.74A4.5 4.5 0 0 0 8 1.5Zm-1.5 12.5h3"
            stroke="currentColor"
            strokeWidth="1.5"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
        </svg>
      );
    case 'important':
      return (
        <svg width="14" height="14" viewBox="0 0 16 16" fill="none" aria-hidden="true">
          <path
            d="M8 2.25 9.65 5.6l3.7.54-2.68 2.6.63 3.68L8 10.68l-3.3 1.74.63-3.68-2.68-2.6 3.7-.54L8 2.25Z"
            stroke="currentColor"
            strokeWidth="1.4"
            strokeLinejoin="round"
          />
        </svg>
      );
    case 'warning':
      return (
        <svg width="14" height="14" viewBox="0 0 16 16" fill="none" aria-hidden="true">
          <path
            d="M8 2.25 14 13H2L8 2.25ZM8 6.5v3m0 2h.01"
            stroke="currentColor"
            strokeWidth="1.5"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
        </svg>
      );
    case 'danger':
      return (
        <svg width="14" height="14" viewBox="0 0 16 16" fill="none" aria-hidden="true">
          <circle cx="8" cy="8" r="6" stroke="currentColor" strokeWidth="1.5" />
          <path
            d="M8 5v3.5m0 2.5h.01"
            stroke="currentColor"
            strokeWidth="1.5"
            strokeLinecap="round"
          />
        </svg>
      );
    case 'info':
    default:
      return (
        <svg width="14" height="14" viewBox="0 0 16 16" fill="none" aria-hidden="true">
          <circle cx="8" cy="8" r="6" stroke="currentColor" strokeWidth="1.5" />
          <path
            d="M8 7.25v3.5m0-5.5h.01"
            stroke="currentColor"
            strokeWidth="1.5"
            strokeLinecap="round"
          />
        </svg>
      );
  }
}

export function Callout({
  variant = 'info',
  title,
  collapsible = false,
  defaultOpen = true,
  compact = false,
  actions,
  children,
  className = '',
  testId,
}: CalloutProps) {
  const classes = [
    'kb-callout',
    `kb-callout--${variant}`,
    compact ? 'kb-callout--compact' : '',
    className,
  ]
    .filter(Boolean)
    .join(' ');

  if (collapsible) {
    const resolvedTitle = title ?? DEFAULT_TITLES[variant];
    return (
      <aside
        role="note"
        className={classes}
        data-callout-variant={variant}
        data-testid={testId}
      >
        <details className="kb-callout__details" open={defaultOpen}>
          <summary className="kb-callout__summary">
            <span className="kb-callout__title-row">
              <span className="kb-callout__icon">
                <VariantIcon variant={variant} />
              </span>
              <span className="kb-callout__title">{resolvedTitle}</span>
            </span>
            <span className="kb-callout__actions">
              {actions}
              <span className="kb-callout__chevron" aria-hidden="true">
                ▼
              </span>
            </span>
          </summary>
          <div className="kb-callout__body">{children}</div>
        </details>
      </aside>
    );
  }

  if (title !== undefined && title !== null) {
    return (
      <aside
        role="note"
        className={classes}
        data-callout-variant={variant}
        data-testid={testId}
      >
        <div className="kb-callout__header">
          <div className="kb-callout__title-row">
            <span className="kb-callout__icon">
              <VariantIcon variant={variant} />
            </span>
            <span className="kb-callout__title">{title}</span>
          </div>
          {actions ? <div className="kb-callout__actions">{actions}</div> : null}
        </div>
        <div className="kb-callout__body">{children}</div>
      </aside>
    );
  }

  return (
    <aside
      role="note"
      className={classes}
      data-callout-variant={variant}
      data-testid={testId}
    >
      <div className="kb-callout__body kb-callout__body--with-icon">
        <span className="kb-callout__icon">
          <VariantIcon variant={variant} />
        </span>
        <div className="kb-callout__body-content">{children}</div>
        {actions ? <div className="kb-callout__actions">{actions}</div> : null}
      </div>
    </aside>
  );
}
