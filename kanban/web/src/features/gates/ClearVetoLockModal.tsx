// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import React, { useEffect, useRef, useState, type JSX } from 'react';
import { createPortal } from 'react-dom';
import { apiClient, apiFetch } from '../../api/client';
import { useFocusTrap } from '../drawer/useFocusTrap';
import './gates.css';

export const MAX_VETO_RESET_NOTE_LENGTH = 500;

export interface BulkResetReworkBreakersResponse {
  status: string;
  project_key: string;
  unlocked_count: number;
  unlocked_keys: string[];
  skipped_pending_keys: string[];
}

export interface ClearVetoLockModalProps {
  isOpen: boolean;
  /** Single issue key to clear (used when mode === 'single'). */
  issueKey?: string | undefined;
  /** Single or project-wide bulk mode (KAN-986). */
  mode?: 'single' | 'bulk' | undefined;
  /** Project key for project-wide bulk reset (used when mode === 'bulk'). */
  projectKey?: string | undefined;
  /** Locked ticket count shown in bulk confirmation copy. */
  lockedCount?: number | undefined;
  /** Issue keys for bulk mode fallback when projectKey is omitted. */
  issueKeys?: string[] | undefined;
  /** Optional custom submit handler. */
  onConfirm?: ((note: string | null, keys: string[]) => Promise<void>) | undefined;
  /** Callback fired after single or bulk reset completes with unlocked keys. */
  onCleared?: ((issueKeys: string[]) => void) | undefined;
  /** Optional callback fired with full response payload on project-wide bulk reset. */
  onBulkCleared?: ((result: BulkResetReworkBreakersResponse) => void) | undefined;
  onClose: () => void;
}

function extractApiErrorMessage(err: unknown): string {
  if (err && typeof err === 'object') {
    const obj = err as Record<string, unknown>;
    if (typeof obj.detail === 'string' && obj.detail.trim()) {
      return obj.detail;
    }
    if (typeof obj.message === 'string' && obj.message.trim()) {
      return obj.message;
    }
    if (typeof obj.title === 'string' && obj.title.trim()) {
      return obj.title;
    }
  }
  if (err instanceof Error && err.message.trim()) {
    return err.message;
  }
  return 'Failed to clear veto lock. Please try again.';
}

/**
 * Confirmation modal for clearing a tripped rework loop veto lock.
 * Initial focus lands on Confirm Clear Veto Lock for fast Enter -> Enter confirmation
 * while preventing accidental single-tap mobile unlocks.
 */
function ClearVetoLockModalInner({
  issueKey,
  mode = 'single',
  projectKey,
  lockedCount,
  issueKeys,
  onConfirm,
  onCleared,
  onBulkCleared,
  onClose,
}: Omit<ClearVetoLockModalProps, 'isOpen'>): JSX.Element {
  const [note, setNote] = useState('');
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const dialogRef = useRef<HTMLDivElement | null>(null);
  const confirmBtnRef = useRef<HTMLButtonElement | null>(null);

  useFocusTrap(true, dialogRef, {
    autoFocus: false,
    onEscape: () => {
      if (!isSubmitting) {
        onClose();
      }
    },
  });

  useEffect(() => {
    const timer = window.setTimeout(() => {
      confirmBtnRef.current?.focus();
    }, 0);
    return () => {
      window.clearTimeout(timer);
    };
  }, []);

  const targetKeys =
    mode === 'bulk'
      ? (issueKeys ?? []).filter((k) => k.trim().length > 0)
      : issueKey
        ? [issueKey]
        : [];
  const isProjectBulk = mode === 'bulk' && Boolean(projectKey && projectKey.trim().length > 0);
  const effectiveBulkCount = lockedCount ?? targetKeys.length;
  const canSubmit = isProjectBulk ? effectiveBulkCount > 0 : targetKeys.length > 0;

  const titleNode = isProjectBulk ? (
    <>
      Unlock{' '}
      <span className="clear-veto-modal__count">{String(effectiveBulkCount)}</span>{' '}
      locked {effectiveBulkCount === 1 ? 'ticket' : 'tickets'} in{' '}
      <span className="clear-veto-modal__issue-key">{projectKey}</span>?
    </>
  ) : mode === 'bulk' && targetKeys.length > 1 ? (
    <>
      Clear Veto Lock ({String(targetKeys.length)} tickets)
    </>
  ) : targetKeys[0] ? (
    <>
      Clear Veto Lock on{' '}
      <span className="clear-veto-modal__issue-key">{targetKeys[0]}</span>
    </>
  ) : (
    'Clear Veto Lock'
  );

  const handleStopBubble = (e: React.SyntheticEvent): void => {
    e.stopPropagation();
  };

  const handleKeyDownStopBubble = (e: React.KeyboardEvent): void => {
    e.stopPropagation();
    if (e.key === 'Escape' && !isSubmitting) {
      e.preventDefault();
      onClose();
    }
  };

  const handleSubmit = async (): Promise<void> => {
    if (isSubmitting || !canSubmit) {
      return;
    }
    setIsSubmitting(true);
    setError(null);
    const trimmed = note.trim();
    const noteValue = trimmed.length > 0 ? trimmed.slice(0, MAX_VETO_RESET_NOTE_LENGTH) : null;

    try {
      if (onConfirm) {
        await onConfirm(noteValue, targetKeys);
        onCleared?.(targetKeys);
      } else if (isProjectBulk && projectKey) {
        const rawFetch = apiFetch as unknown as (
          method: string,
          path: string,
          options: unknown,
        ) => Promise<BulkResetReworkBreakersResponse>;
        const res = await rawFetch('POST', '/api/v1/projects/{project_ref}/reset-rework-breakers', {
          params: { project_ref: projectKey },
          body: { note: noteValue },
        });
        onBulkCleared?.(res);
        onCleared?.(res.unlocked_keys);
      } else {
        for (const key of targetKeys) {
          await apiClient.post('/api/v1/issues/{issue_key}/reset-rework-breaker', {
            params: { issue_key: key },
            body: { note: noteValue },
          });
        }
        onCleared?.(targetKeys);
      }
      onClose();
    } catch (err: unknown) {
      setError(extractApiErrorMessage(err));
    } finally {
      setIsSubmitting(false);
    }
  };

  const modalContent = (
    <div
      className="clear-veto-modal-backdrop"
      role="presentation"
      data-testid="clear-veto-lock-backdrop"
      onClick={(e) => {
        e.stopPropagation();
        if (!isSubmitting && e.target === e.currentTarget) {
          onClose();
        }
      }}
      onPointerDown={handleStopBubble}
      onKeyDown={handleKeyDownStopBubble}
    >
      <div
        ref={dialogRef}
        className="clear-veto-modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby="clear-veto-lock-title"
        aria-describedby="clear-veto-lock-desc"
        data-testid="clear-veto-lock-modal"
        onClick={handleStopBubble}
        onPointerDown={handleStopBubble}
      >
        <div className="clear-veto-modal__header">
          <h2 id="clear-veto-lock-title" className="clear-veto-modal__title">
            <span aria-hidden="true">🛑🤖</span> {titleNode}
          </h2>
          <button
            type="button"
            className="clear-veto-modal__close"
            data-testid="clear-veto-lock-close-btn"
            aria-label="Cancel clear veto lock"
            disabled={isSubmitting}
            onClick={(e) => {
              e.stopPropagation();
              onClose();
            }}
          >
            ✕
          </button>
        </div>

        <form
          className="clear-veto-modal__form"
          onSubmit={(e) => {
            e.preventDefault();
            e.stopPropagation();
            void handleSubmit();
          }}
        >
          <p id="clear-veto-lock-desc" className="clear-veto-modal__description">
            {isProjectBulk
              ? 'This will reset consecutive gate rejection streaks to 0 on all eligible locked tickets in this project and skip any tickets with a pending transition gate. Only authorized human admins can perform a bulk unlock.'
              : 'This will reset the consecutive gate rejection streak to 0 and allow workflow transitions to resume. Only authorized human users can clear a veto lock.'}
          </p>

          {error && (
            <div
              className="clear-veto-modal__error"
              role="alert"
              data-testid="clear-veto-lock-error"
            >
              {error}
            </div>
          )}

          <div className="clear-veto-modal__field">
            <div className="clear-veto-modal__label-row">
              <label htmlFor="clear-veto-lock-note" className="clear-veto-modal__label">
                Audit Note (optional)
              </label>
              <span className="clear-veto-modal__counter" data-testid="clear-veto-lock-char-count">
                {String(note.length)}/{String(MAX_VETO_RESET_NOTE_LENGTH)}
              </span>
            </div>
            <textarea
              id="clear-veto-lock-note"
              data-testid="clear-veto-lock-note-input"
              className="clear-veto-modal__textarea"
              maxLength={MAX_VETO_RESET_NOTE_LENGTH}
              rows={3}
              placeholder="Explain why this veto lock is being cleared (recorded in audit log)..."
              value={note}
              disabled={isSubmitting}
              onChange={(e) => {
                setNote(e.target.value.slice(0, MAX_VETO_RESET_NOTE_LENGTH));
              }}
              onKeyDown={(e) => {
                if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') {
                  e.preventDefault();
                  e.stopPropagation();
                  void handleSubmit();
                }
              }}
            />
          </div>

          <div className="clear-veto-modal__actions">
            <button
              type="button"
              className="clear-veto-modal__btn clear-veto-modal__btn--cancel"
              data-testid="clear-veto-lock-cancel-btn"
              disabled={isSubmitting}
              onClick={(e) => {
                e.stopPropagation();
                onClose();
              }}
            >
              Cancel
            </button>
            <button
              ref={confirmBtnRef}
              type="submit"
              className="clear-veto-modal__btn clear-veto-modal__btn--confirm"
              data-testid="clear-veto-lock-confirm-btn"
              disabled={isSubmitting || !canSubmit}
            >
              {isProjectBulk
                ? isSubmitting
                  ? 'Unlocking...'
                  : 'Confirm Unlock All'
                : isSubmitting
                  ? 'Clearing...'
                  : 'Confirm Clear Veto Lock'}
            </button>
          </div>
        </form>
      </div>
    </div>
  );

  return typeof document !== 'undefined'
    ? createPortal(modalContent, document.body)
    : modalContent;
}

export function ClearVetoLockModal({
  isOpen,
  ...props
}: ClearVetoLockModalProps): JSX.Element | null {
  if (!isOpen) {
    return null;
  }
  return <ClearVetoLockModalInner {...props} />;
}
