/**
 * Calm, dismissible banner shown when a user deep-links to a disabled workspace or project view (KAN-602).
 * Uses `<Callout variant="info">` (`role="note"`, zero `role="alert"`, zero inline styles).
 */

import React, { useState, type JSX } from 'react';
import { useLocation } from 'react-router';
import { Callout } from '../../components/ui/Callout';
import './featureToggles.css';

export interface FeatureDisabledLocationState {
  readonly featureDisabledNotice?: string | undefined;
}

export function FeatureDisabledBanner(): JSX.Element | null {
  const location = useLocation();
  const [dismissedLocationKey, setDismissedLocationKey] = useState<string | null>(null);

  const rawState = location.state as FeatureDisabledLocationState | null | undefined;
  const notice =
    rawState && typeof rawState.featureDisabledNotice === 'string'
      ? rawState.featureDisabledNotice.trim()
      : '';

  if (!notice || dismissedLocationKey === location.key) {
    return null;
  }

  return (
    <div className="kb-feature-disabled-banner-host">
      <Callout
        variant="info"
        compact
        testId="feature-disabled-notice"
        className="kb-feature-disabled-banner"
        actions={
          <button
            type="button"
            className="kb-btn kb-btn-secondary kb-btn-xs kb-feature-disabled-dismiss-btn"
            data-testid="feature-disabled-notice-dismiss"
            aria-label="Dismiss disabled view notice"
            onClick={() => {
              setDismissedLocationKey(location.key);
            }}
          >
            Dismiss
          </button>
        }
      >
        <span>{notice}</span>
      </Callout>
    </div>
  );
}
