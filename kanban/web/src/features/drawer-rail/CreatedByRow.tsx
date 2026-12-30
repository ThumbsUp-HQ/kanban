import React, { useState, type JSX } from 'react';
import { isAal2StepUpCode } from '../../api/problem';
import type { CreatorSummary, IssueDetail } from '../drawer/slots';
import { EmojiHint } from '../../components/emoji/EmojiHint';
import { UserAvatar } from '../../components/user/UserAvatar';

export interface CreatedByRowProps {
  issue: IssueDetail;
  isAdmin: boolean;
  onOverrideCreator: (payload: { created_by: string; reason: string }) => Promise<void>;
}

export function normalizeHandle(handle: string): string {
  return handle.trim().replace(/^@+/, '');
}

export function isAgentPrincipal(p?: CreatorSummary | string | null): boolean {
  if (!p || typeof p === 'string') return false;
  const candidate = p as CreatorSummary & { type?: string; is_agent?: boolean };
  return candidate.type === 'AGENT' || candidate.is_agent === true;
}

function formatPrincipalHandle(p?: CreatorSummary | string | null): string {
  if (!p) return 'Unknown';
  if (typeof p === 'string') {
    const clean = normalizeHandle(p);
    return clean ? `@${clean}` : 'Unknown';
  }
  if (p.redacted) {
    return p.label ?? '1 External Collaborator';
  }
  const clean = p.handle ? normalizeHandle(p.handle) : '';
  return clean ? `@${clean}` : 'Unknown';
}

function formatPrincipal(p?: CreatorSummary | string | null): string {
  if (!p) return 'Unknown';
  if (typeof p === 'string') {
    const clean = normalizeHandle(p);
    return clean ? `@${clean}` : 'Unknown';
  }
  if (p.redacted) {
    return p.label ?? '1 External Collaborator';
  }
  if (isAgentPrincipal(p) && p.display_name?.trim()) {
    return p.display_name.trim();
  }
  const clean = p.handle ? normalizeHandle(p.handle) : '';
  return clean ? `@${clean}` : 'Unknown';
}

export function CreatedByRow({
  issue,
  isAdmin,
  onOverrideCreator,
}: CreatedByRowProps): JSX.Element {
  const [isModalOpen, setIsModalOpen] = useState(false);
  const [newCreator, setNewCreator] = useState('');
  const [reason, setReason] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [isSubmitting, setIsSubmitting] = useState(false);

  const prov = issue.provenance;
  const isOverridden = prov?.overridden ?? false;

  const currentCreatorStr = formatPrincipal(prov?.created_by);
  const currentCreatorHandle = formatPrincipalHandle(prov?.created_by);
  const currentCreatorTooltip =
    isAgentPrincipal(prov?.created_by) && currentCreatorHandle !== 'Unknown' && currentCreatorHandle !== currentCreatorStr
      ? `${currentCreatorStr} (${currentCreatorHandle})`
      : undefined;
  const origCreatorStr = formatPrincipal(prov?.original_created_by ?? prov?.created_by);
  const modifierStr = formatPrincipal(prov?.creator_modified_by);
  const modifiedAt = prov?.creator_modified_at ?? '';
  const overrideReason = prov?.reason ?? '';

  const popoverContent = isOverridden
    ? `Originally created by ${origCreatorStr} - overridden to ${currentCreatorStr} by ${modifierStr} on ${modifiedAt}. Reason: ${overrideReason}`
    : '';

  const handleSubmit = async (e: React.SyntheticEvent): Promise<void> => {
    e.preventDefault();
    const trimmedUser = normalizeHandle(newCreator);
    const trimmedReason = reason.trim();

    if (!trimmedUser) {
      setError('Please provide a valid user handle or UUID.');
      return;
    }
    if (trimmedReason.length < 10) {
      setError('Reason must be at least 10 characters.');
      return;
    }
    if (trimmedReason.length > 500) {
      setError('Reason cannot exceed 500 characters.');
      return;
    }

    setError(null);
    setIsSubmitting(true);
    try {
      await onOverrideCreator({ created_by: trimmedUser, reason: trimmedReason });
      setIsModalOpen(false);
      setNewCreator('');
      setReason('');
    } catch (err: unknown) {
      if (
        typeof err === 'object' &&
        err !== null &&
        (('code' in err && isAal2StepUpCode((err as { code: string }).code)) ||
          ('status' in err && (err as { status: number }).status === 403))
      ) {
        setError('AAL2 second-factor authentication is required to override issue creator.');
      } else if (err instanceof Error) {
        setError(err.message);
      } else {
        setError('Failed to override creator.');
      }
    } finally {
      setIsSubmitting(false);
    }
  };

  return (
    <div className="prop-row" data-prop="created-by">
      <span className="prop-row__label">Created by</span>
      <div className="prop-row__value">
        <div className="creator-row__container">
          {prov?.created_by && typeof prov.created_by === 'object' ? (
            isAgentPrincipal(prov.created_by) ? (
              <EmojiHint kind="agent" label={currentCreatorTooltip ?? 'Autonomous agent'} />
            ) : (
              <UserAvatar
                size="sm"
                avatarUrl={(prov.created_by as { avatar_url?: string | null }).avatar_url}
                displayName={(prov.created_by as { display_name?: string | null }).display_name}
                handle={prov.created_by.handle ? normalizeHandle(prov.created_by.handle) || undefined : undefined}
                principalId={prov.created_by.id}
                redacted={prov.created_by.redacted}
              />
            )
          ) : typeof prov?.created_by === 'string' ? (
            <UserAvatar size="sm" handle={normalizeHandle(prov.created_by) || undefined} />
          ) : null}
          <span
            className="creator-name"
            data-testid="creator-handle"
            title={currentCreatorTooltip}
          >
            {currentCreatorStr}
          </span>

          {isOverridden ? (
            <EmojiHint
              kind="creatorOverride"
              content={popoverContent}
              label="Creator overridden"
            />
          ) : null}

          {isAdmin ? (
            <button
              type="button"
              className="creator-row__change-btn"
              onClick={() => { setIsModalOpen(true); }}
            >
              Change...
            </button>
          ) : null}
        </div>

        {isModalOpen ? (
          <div className="override-modal-backdrop" role="dialog" aria-modal="true">
            <div className="override-modal">
              <h3 className="override-modal__title">Override Issue Creator</h3>
              <form onSubmit={(e) => { void handleSubmit(e); }} className="override-modal__form">
                <div>
                  <label
                    htmlFor="override-creator-input"
                    className="override-modal__label"
                  >
                    New Creator (@handle or UUID)
                  </label>
                  <input
                    id="override-creator-input"
                    type="text"
                    className="prop-row__input override-modal__input"
                    placeholder="e.g. maya"
                    value={newCreator}
                    onChange={(e) => { setNewCreator(e.target.value); }}
                    required
                  />
                </div>

                <div>
                  <label
                    htmlFor="override-reason-input"
                    className="override-modal__label"
                  >
                    Administrative Reason (10-500 characters)
                  </label>
                  <textarea
                    id="override-reason-input"
                    className="override-modal__textarea"
                    placeholder="Provide reason for creator reassignment..."
                    value={reason}
                    onChange={(e) => { setReason(e.target.value); }}
                    required
                  />
                </div>

                {error ? (
                  <div className="prop-row__alert" role="alert">
                    {error}
                  </div>
                ) : null}

                <div className="override-modal__actions">
                  <button
                    type="button"
                    className="override-modal__cancel-btn"
                    onClick={() => { setIsModalOpen(false); }}
                    disabled={isSubmitting}
                  >
                    Cancel
                  </button>
                  <button
                    type="submit"
                    className="override-modal__submit-btn"
                    disabled={isSubmitting}
                  >
                    {isSubmitting ? 'Saving...' : 'Override'}
                  </button>
                </div>
              </form>
            </div>
          </div>
        ) : null}
      </div>
    </div>
  );
}
