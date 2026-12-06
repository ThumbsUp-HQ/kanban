/**
 * Create Workspace Modal (KB-UX-05, S1.1, S3.3, KANBA-175).
 *
 * Accessible modal dialog for creating a new Workspace via `POST /api/v1/workspaces`,
 * with CSRF token protection and instant workspace switching/navigation.
 */

import React, { useContext, useEffect, useRef, useState, type JSX, type SyntheticEvent } from 'react';
import { QueryClientContext } from '@tanstack/react-query';
import { apiFetch } from '../../api/client';
import { ApiProblem } from '../../api/problem';
import { qk } from '../../api/queryKeys';
import {
  EntityIconPicker,
  type EntityIconPickerValue,
  type EntityIconType,
} from '../../components/entity/EntityIconPicker';
import { ensureSessionCsrfToken } from '../auth/useSessionGuard';
import { FieldHelpHint } from '../../components/help/FieldHelpHint';
import { useFocusTrap } from '../drawer/useFocusTrap';
import {
  isTopLevelOverlayOpen,
  useBackdropDismiss,
} from '../../hooks/useBackdropDismiss';
import './CreateWorkspaceModal.css';

export interface CreatedWorkspace {
  readonly id: string;
  readonly name: string;
  readonly slug: string;
  readonly icon_type?: EntityIconType;
  readonly icon_emoji?: string | null;
  readonly icon_url?: string | null;
}

const DEFAULT_ICON_VALUE: EntityIconPickerValue = {
  iconType: 'letters',
  iconEmoji: null,
};

export interface CreateWorkspaceModalProps {
  readonly isOpen: boolean;
  readonly onClose: () => void;
  readonly onCreated?: (workspace: CreatedWorkspace) => void;
}

export const WORKSPACE_SLUG_PATTERN = /^[a-z0-9][a-z0-9-]{1,62}[a-z0-9]$/;

/**
 * Derives a valid lowercase kebab-case slug from a display name.
 */
export function suggestWorkspaceSlug(name: string): string {
  const cleaned = name
    .toLowerCase()
    .trim()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '');

  if (!cleaned) {
    return '';
  }
  if (cleaned.length === 1) {
    return `${cleaned}-ws`;
  }
  return cleaned.slice(0, 64);
}

export function CreateWorkspaceModal({
  isOpen,
  onClose,
  onCreated,
}: CreateWorkspaceModalProps): JSX.Element | null {
  const queryClient = useContext(QueryClientContext);
  const [name, setName] = useState('');
  const [slug, setSlug] = useState('');
  const [slugTouched, setSlugTouched] = useState(false);
  const [iconValue, setIconValue] = useState<EntityIconPickerValue>(DEFAULT_ICON_VALUE);
  const [createdWorkspace, setCreatedWorkspace] = useState<CreatedWorkspace | null>(null);
  const [iconUploadError, setIconUploadError] = useState<string | null>(null);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [isSubmitting, setIsSubmitting] = useState(false);

  const nameInputRef = useRef<HTMLInputElement | null>(null);
  const dialogRef = useRef<HTMLDivElement | null>(null);

  const resetForm = (): void => {
    setName('');
    setSlug('');
    setSlugTouched(false);
    setIconValue(DEFAULT_ICON_VALUE);
    setCreatedWorkspace(null);
    setIconUploadError(null);
    setErrorMessage(null);
    setIsSubmitting(false);
  };

  const finalizeWorkspaceCreation = (workspace: CreatedWorkspace): void => {
    void queryClient?.invalidateQueries({ queryKey: ['workspaces'] });
    void queryClient?.invalidateQueries({ queryKey: qk.projects() });
    if (typeof window !== 'undefined') {
      window.dispatchEvent(new CustomEvent('kb:workspace-updated', { detail: workspace }));
    }
    resetForm();
    onCreated?.(workspace);
    onClose();
  };

  const handleClose = (): void => {
    if (createdWorkspace) {
      finalizeWorkspaceCreation(createdWorkspace);
      return;
    }
    resetForm();
    onClose();
  };

  const backdropDismissProps = useBackdropDismiss(handleClose, {
    enabled: isOpen,
    shouldDismiss: () => !isSubmitting && !isTopLevelOverlayOpen(),
  });

  useFocusTrap(isOpen, dialogRef, {
    autoFocus: true,
    initialFocusRef: nameInputRef,
    onEscape: handleClose,
  });

  useEffect(() => {
    if (!isOpen) {
      return;
    }

    const timer = setTimeout(() => {
      nameInputRef.current?.focus();
    }, 0);

    return () => {
      clearTimeout(timer);
    };
  }, [isOpen]);

  if (!isOpen) {
    return null;
  }

  const handleNameChange = (value: string): void => {
    setName(value);
    if (!slugTouched) {
      setSlug(suggestWorkspaceSlug(value));
    }
    if (errorMessage) {
      setErrorMessage(null);
    }
  };

  const handleSlugChange = (value: string): void => {
    setSlugTouched(true);
    setSlug(
      value
        .toLowerCase()
        .replace(/[^a-z0-9-]/g, '')
        .slice(0, 64),
    );
    if (errorMessage) {
      setErrorMessage(null);
    }
  };

  const uploadWorkspaceIcon = async (
    targetWorkspace: CreatedWorkspace,
    imageBlob: Blob | File,
    imageFilename?: string | null,
  ): Promise<void> => {
    setIconUploadError(null);
    setErrorMessage(null);
    setIsSubmitting(true);

    try {
      const freshCsrf = await ensureSessionCsrfToken();
      const formData = new FormData();
      formData.append('file', imageBlob, imageFilename ?? 'icon.png');
      const updated = (await apiFetch(
        'PUT',
        `/api/v1/workspaces/${encodeURIComponent(targetWorkspace.id)}/icon` as never,
        {
          headers: freshCsrf ? { 'X-CSRF-Token': freshCsrf } : undefined,
          body: formData,
        },
      )) as CreatedWorkspace;
      finalizeWorkspaceCreation(updated);
    } catch (err) {
      const msg =
        err instanceof ApiProblem
          ? (err.detail ?? err.message)
          : err instanceof Error
            ? err.message
            : 'Failed to upload workspace icon.';
      setIconUploadError(msg);
      setIsSubmitting(false);
    }
  };

  const handleSubmit = async (e: SyntheticEvent): Promise<void> => {
    e.preventDefault();

    if (createdWorkspace) {
      if (iconValue.iconType === 'image' && iconValue.imageBlob) {
        await uploadWorkspaceIcon(createdWorkspace, iconValue.imageBlob, iconValue.imageFilename);
      } else {
        finalizeWorkspaceCreation(createdWorkspace);
      }
      return;
    }

    const trimmedName = name.trim();
    const cleanSlug = slug.trim().toLowerCase();

    if (!trimmedName) {
      setErrorMessage('Workspace name is required.');
      return;
    }
    if (!WORKSPACE_SLUG_PATTERN.test(cleanSlug)) {
      setErrorMessage(
        'Workspace slug must be 3-64 lowercase alphanumeric characters or hyphens, starting and ending with alphanumeric characters.',
      );
      return;
    }

    setErrorMessage(null);
    setIconUploadError(null);
    setIsSubmitting(true);

    try {
      const csrfToken = await ensureSessionCsrfToken();
      const headers: Record<string, string> = {
        'Content-Type': 'application/json',
        Accept: 'application/json',
      };
      if (csrfToken) {
        headers['X-CSRF-Token'] = csrfToken;
      }

      const payload: Record<string, unknown> = {
        name: trimmedName,
        slug: cleanSlug,
        icon_type: iconValue.iconType === 'emoji' && iconValue.iconEmoji ? 'emoji' : 'letters',
      };
      if (iconValue.iconType === 'emoji' && iconValue.iconEmoji) {
        payload.icon_emoji = iconValue.iconEmoji;
      }

      const res = await fetch('/api/v1/workspaces', {
        method: 'POST',
        headers,
        credentials: 'same-origin',
        body: JSON.stringify(payload),
      });

      if (!res.ok) {
        const body = (await res.json().catch(() => ({}))) as {
          detail?: string | { detail?: string };
        };
        const detail = body.detail;
        const msg =
          typeof detail === 'string'
            ? detail
            : typeof detail === 'object' && 'detail' in detail && typeof detail.detail === 'string'
              ? detail.detail
              : `Server returned ${String(res.status)}`;
        setErrorMessage(msg);
        setIsSubmitting(false);
        return;
      }

      const created = (await res.json()) as CreatedWorkspace;
      if (iconValue.iconType === 'image' && iconValue.imageBlob) {
        setCreatedWorkspace(created);
        await uploadWorkspaceIcon(created, iconValue.imageBlob, iconValue.imageFilename);
        return;
      }

      finalizeWorkspaceCreation(created);
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Network error creating workspace';
      setErrorMessage(msg);
      setIsSubmitting(false);
    }
  };

  return (
    <>
      <div
        className="kb-create-workspace-scrim"
        data-testid="create-workspace-scrim"
        {...backdropDismissProps}
      />
      <div
        ref={dialogRef}
        className="kb-create-workspace-dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby="kb-create-workspace-title"
      >
        <div className="kb-create-workspace-header">
          <h2 id="kb-create-workspace-title" className="kb-create-workspace-title">
            Create New Workspace
          </h2>
          <button
            type="button"
            className="kb-create-workspace-close"
            onClick={handleClose}
            aria-label="Close dialog"
          >
            ✕
          </button>
        </div>

        <form
          onSubmit={(e) => {
            void handleSubmit(e);
          }}
          className="kb-create-workspace-form"
        >
          <EntityIconPicker
            entityKind="workspace"
            name={name}
            value={iconValue}
            onChange={(next) => {
              setIconValue(next);
              if (iconUploadError) {
                setIconUploadError(null);
              }
            }}
            disabled={isSubmitting}
          />

          {errorMessage && (
            <div
              className="kb-create-workspace-error"
              role="alert"
              data-testid="create-workspace-error"
            >
              {errorMessage}
            </div>
          )}

          {createdWorkspace && iconUploadError && (
            <div
              className="kb-create-workspace-icon-alert"
              role="alert"
              data-testid="create-workspace-icon-error"
            >
              <p className="kb-create-workspace-icon-alert-msg">
                Workspace <strong>{createdWorkspace.name}</strong> was created, but icon upload failed:{' '}
                {iconUploadError}
              </p>
              <div className="kb-create-workspace-icon-alert-actions">
                {(() => {
                  const pendingBlob = iconValue.imageBlob;
                  return pendingBlob ? (
                    <button
                      type="button"
                      className="kb-create-workspace-retry-btn"
                      data-testid="create-workspace-retry-icon-btn"
                      disabled={isSubmitting}
                      onClick={() => {
                        void uploadWorkspaceIcon(
                          createdWorkspace,
                          pendingBlob,
                          iconValue.imageFilename,
                        );
                      }}
                    >
                      Retry Icon Upload
                    </button>
                  ) : null;
                })()}
                <button
                  type="button"
                  className="kb-create-workspace-continue-btn"
                  data-testid="create-workspace-continue-letters-btn"
                  disabled={isSubmitting}
                  onClick={() => {
                    finalizeWorkspaceCreation(createdWorkspace);
                  }}
                >
                  Continue with Letters
                </button>
              </div>
            </div>
          )}

          <div className="kb-create-workspace-field">
            <label htmlFor="kb-workspace-name" className="kb-create-workspace-label">
              Workspace Name <span className="kb-create-workspace-req">*</span>
            </label>
            <input
              ref={nameInputRef}
              id="kb-workspace-name"
              type="text"
              className="kb-create-workspace-input"
              value={name}
              onChange={(e) => {
                handleNameChange(e.target.value);
              }}
              placeholder="e.g. Acme Corp, Engineering"
              maxLength={128}
              autoComplete="off"
              disabled={isSubmitting || createdWorkspace !== null}
            />
          </div>

          <div className="kb-create-workspace-field">
            <div className="kb-create-workspace-label-row">
              <label htmlFor="kb-workspace-slug" className="kb-create-workspace-label">
                Workspace Slug <span className="kb-create-workspace-req">*</span>
              </label>
              <FieldHelpHint
                title="Workspace Slug"
                summary="Unique lowercase alphanumeric URL slug identifying this tenant partition."
                validValues={['2 to 64 lowercase alphanumeric chars and hyphens']}
                docHref="/docs/studio-configuration-reference#workspace-studio-configuration-table"
                testId="create-ws-slug-help"
                forControlId="kb-workspace-slug"
              />
            </div>
            <input
              id="kb-workspace-slug"
              type="text"
              className="kb-create-workspace-input kb-create-workspace-slug"
              value={slug}
              onChange={(e) => {
                handleSlugChange(e.target.value);
              }}
              placeholder="e.g. acme-corp"
              maxLength={64}
              autoComplete="off"
              disabled={isSubmitting || createdWorkspace !== null}
            />
          </div>

          <div className="kb-create-workspace-actions">
            <button
              type="submit"
              data-testid="create-workspace-submit"
              className="kb-create-workspace-submit-btn"
              disabled={isSubmitting || !name.trim() || !slug.trim()}
            >
              {isSubmitting
                ? 'Creating...'
                : createdWorkspace
                  ? 'Retry Icon Upload'
                  : 'Create Workspace'}
            </button>
            <button
              type="button"
              className="kb-create-workspace-cancel-btn"
              onClick={handleClose}
              disabled={isSubmitting}
            >
              Cancel
            </button>
          </div>
        </form>
      </div>
    </>
  );
}
