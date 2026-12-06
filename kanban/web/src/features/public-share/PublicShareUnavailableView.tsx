// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

/**
 * Isolated Unavailable / Revoked Public Share View (KAN-605).
 * Rendered when GET /api/v1/public/shares/:token returns 404 or token is invalid.
 * Discloses zero workspace, project, or authentication details.
 */

import React, { type JSX } from 'react';
import { formatDocumentTitle, useDocumentTitle } from '../../app/documentTitle';
import './PublicShareUnavailableView.css';

export interface PublicShareUnavailableViewProps {
  readonly message?: string | undefined;
}

export function PublicShareUnavailableView({
  message = 'This public share link is invalid or has been revoked.',
}: PublicShareUnavailableViewProps): JSX.Element {
  useDocumentTitle(formatDocumentTitle(['Share Unavailable']));

  return (
    <main
      className="kb-public-unavailable"
      data-testid="public-share-unavailable-view"
      aria-labelledby="public-share-unavailable-title"
    >
      <section className="kb-public-unavailable__card">
        <div className="kb-public-unavailable__brand" aria-hidden="true">
          👍kanban
        </div>
        <div className="kb-public-unavailable__icon" aria-hidden="true">
          🔒
        </div>
        <h1 id="public-share-unavailable-title" className="kb-public-unavailable__title">
          Public Share Unavailable
        </h1>
        <p className="kb-public-unavailable__message" data-testid="public-share-unavailable-message">
          {message}
        </p>
        <p className="kb-public-unavailable__hint">
          If you believe you should have access, request an updated public share link from a
          workspace administrator.
        </p>
      </section>
    </main>
  );
}
