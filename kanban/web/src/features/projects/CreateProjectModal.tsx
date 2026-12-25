/**
 * Create Project Modal (KANBA-166 / KB-QA-05).
 *
 * Accessible modal dialog for creating a new Project via `POST /api/v1/projects`,
 * bootstrapping `X-CSRF-Token` from `/api/v1/auth/session` when needed and
 * navigating to `/projects/:identifier/issues`.
 */

import React, { useContext, useEffect, useRef, useState, type JSX, type SyntheticEvent } from 'react';
import { useNavigate } from 'react-router';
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
import type { ProjectEffectiveFeatures } from '../feature-toggles/featureToggles';
import './CreateProjectModal.css';

export interface CreatedProject {
  readonly id: string;
  readonly identifier: string;
  readonly name: string;
  readonly description_markdown?: string;
  readonly modules_enabled?: boolean;
  readonly feature_overrides?: Record<string, boolean> | null;
  readonly effective_features?: Partial<ProjectEffectiveFeatures> | null;
  readonly skip_loaded_sequence_numbers?: boolean;
  readonly is_project_admin?: boolean;
  readonly capabilities?: readonly string[];
  readonly icon_type?: EntityIconType;
  readonly icon_emoji?: string | null;
  readonly icon_url?: string | null;
}

const DEFAULT_ICON_VALUE: EntityIconPickerValue = {
  iconType: 'letters',
  iconEmoji: null,
};

export interface CreateProjectModalProps {
  readonly isOpen: boolean;
  readonly onClose: () => void;
  readonly onCreated?: (project: CreatedProject) => void;
}

export const PROJECT_IDENTIFIER_PATTERN = /^[A-Z][A-Z0-9]{1,9}$/;

/**
 * Derives a valid uppercase 2..10 char project identifier from a display name.
 */
export function suggestProjectIdentifier(name: string): string {
  const cleaned = name
    .toUpperCase()
    .replace(/[^A-Z0-9\s]+/g, ' ')
    .trim();
  if (!cleaned) {
    return '';
  }

  const words = cleaned.split(/\s+/).filter(Boolean);
  let candidate = '';
  if (words.length >= 2) {
    candidate = words
      .map((w) => w.slice(0, 2))
      .join('')
      .slice(0, 6);
  } else {
    /* v8 ignore next */
    candidate = (words[0] ?? '').slice(0, 5);
  }

  // Ensure leading character is A-Z
  candidate = candidate.replace(/^[^A-Z]+/, '');
  if (!candidate) {
    candidate = 'PRJ';
  }
  if (candidate.length < 2) {
    candidate = `${candidate}1`;
  }
  return candidate.slice(0, 10);
}

export function CreateProjectModal({
  isOpen,
  onClose,
  onCreated,
}: CreateProjectModalProps): JSX.Element | null {
  const queryClient = useContext(QueryClientContext);
  const [name, setName] = useState('');
  const [identifier, setIdentifier] = useState('');
  const [identifierTouched, setIdentifierTouched] = useState(false);
  const [description, setDescription] = useState('');
  const [modulesEnabled, setModulesEnabled] = useState(true);
  const [skipLoadedSeq, setSkipLoadedSeq] = useState(false);
  const [skipLoadedSeqTouched, setSkipLoadedSeqTouched] = useState(false);
  const [iconValue, setIconValue] = useState<EntityIconPickerValue>(DEFAULT_ICON_VALUE);
  const [createdProject, setCreatedProject] = useState<CreatedProject | null>(null);
  const [iconUploadError, setIconUploadError] = useState<string | null>(null);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [isSubmitting, setIsSubmitting] = useState(false);

  const nameInputRef = useRef<HTMLInputElement | null>(null);
  const dialogRef = useRef<HTMLDivElement | null>(null);
  const onCloseRef = useRef(onClose);
  const createdProjectRef = useRef<CreatedProject | null>(null);
  useEffect(() => {
    onCloseRef.current = onClose;
    createdProjectRef.current = createdProject;
  });

  let navigateFn: ((to: string) => void) | null = null;
  try {
    const nav = useNavigate();
    navigateFn = (to: string) => {
      void nav(to);
    };
  } catch {
    // Rendered outside Router context
  }

  const resetForm = (): void => {
    setName('');
    setIdentifier('');
    setIdentifierTouched(false);
    setDescription('');
    setModulesEnabled(true);
    setSkipLoadedSeq(false);
    setSkipLoadedSeqTouched(false);
    setIconValue(DEFAULT_ICON_VALUE);
    createdProjectRef.current = null;
    setCreatedProject(null);
    setIconUploadError(null);
    setErrorMessage(null);
    setIsSubmitting(false);
  };

  const finalizeProjectCreation = (project: CreatedProject, shouldNavigate = true): void => {
    void queryClient?.invalidateQueries({ queryKey: qk.projects() });
    void queryClient?.invalidateQueries({ queryKey: qk.project(project.identifier) });
    /* v8 ignore next 5 */
    if (typeof window !== 'undefined') {
      window.dispatchEvent(
        new CustomEvent('kb:project-created', { detail: project }),
      );
    }
    onCreated?.(project);
    resetForm();
    onCloseRef.current();
    if (shouldNavigate) {
      navigateFn?.(`/projects/${project.identifier}/issues`);
    }
  };

  const handleClose = (): void => {
    if (createdProject) {
      finalizeProjectCreation(createdProject, false);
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
    onEscape: () => {
      const pending = createdProjectRef.current;
      if (pending) {
        finalizeProjectCreation(pending, false);
        return;
      }
      resetForm();
      onCloseRef.current();
    },
  });

  useEffect(() => {
    if (!isOpen) {
      return;
    }

    const isMounted = { current: true };
    void (async () => {
      try {
        const res = await fetch('/api/v1/admin/workspace-settings', {
          headers: { Accept: 'application/json' },
          credentials: 'same-origin',
        });
        if (res.ok && isMounted.current) {
          const data = (await res.json()) as { default_skip_loaded_sequence_numbers?: boolean };
          if (typeof data.default_skip_loaded_sequence_numbers === 'boolean') {
            setSkipLoadedSeq(data.default_skip_loaded_sequence_numbers);
          }
        }
      } catch {
        // Inherits default gracefully on submit
      }
    })();

    const timer = setTimeout(() => {
      nameInputRef.current?.focus();
    }, 0);

    return () => {
      isMounted.current = false;
      clearTimeout(timer);
    };
  }, [isOpen]);

  if (!isOpen) {
    return null;
  }

  const handleNameChange = (value: string): void => {
    setName(value);
    if (!identifierTouched) {
      setIdentifier(suggestProjectIdentifier(value));
    }
    if (errorMessage) {
      setErrorMessage(null);
    }
  };

  const handleIdentifierChange = (value: string): void => {
    setIdentifierTouched(true);
    setIdentifier(value.toUpperCase().replace(/[^A-Z0-9]/g, '').slice(0, 10));
    if (errorMessage) {
      setErrorMessage(null);
    }
  };

  const uploadProjectIcon = async (
    targetProject: CreatedProject,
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
        `/api/v1/projects/${encodeURIComponent(targetProject.identifier)}/icon` as never,
        {
          headers: freshCsrf ? { 'X-CSRF-Token': freshCsrf } : undefined,
          body: formData,
        },
      )) as CreatedProject;
      finalizeProjectCreation(updated);
    } catch (err) {
      const msg =
        err instanceof ApiProblem
          ? (err.detail ?? err.message)
          : err instanceof Error
            ? err.message
            : 'Failed to upload project icon.';
      setIconUploadError(msg);
      setIsSubmitting(false);
    }
  };

  const handleSubmit = async (e: SyntheticEvent): Promise<void> => {
    e.preventDefault();

    if (createdProject) {
      if (iconValue.iconType === 'image' && iconValue.imageBlob) {
        await uploadProjectIcon(createdProject, iconValue.imageBlob, iconValue.imageFilename);
      } else {
        finalizeProjectCreation(createdProject);
      }
      return;
    }

    const trimmedName = name.trim();
    const cleanId = identifier.trim().toUpperCase();

    if (!trimmedName) {
      setErrorMessage('Project name is required.');
      return;
    }
    if (!PROJECT_IDENTIFIER_PATTERN.test(cleanId)) {
      setErrorMessage(
        'Identifier must be 2-10 uppercase characters starting with a letter (A-Z, 0-9).',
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

      const createPayload: Record<string, unknown> = {
        name: trimmedName,
        identifier: cleanId,
        description_markdown: description.trim(),
        modules_enabled: modulesEnabled,
        icon_type: iconValue.iconType === 'emoji' && iconValue.iconEmoji ? 'emoji' : 'letters',
      };
      if (iconValue.iconType === 'emoji' && iconValue.iconEmoji) {
        createPayload.icon_emoji = iconValue.iconEmoji;
      }
      if (skipLoadedSeqTouched) {
        createPayload.skip_loaded_sequence_numbers = skipLoadedSeq;
      }

      const res = await fetch('/api/v1/projects', {
        method: 'POST',
        headers,
        credentials: 'same-origin',
        body: JSON.stringify(createPayload),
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
              : `Failed to create project (HTTP ${String(res.status)})`;
        throw new Error(msg);
      }

      const created = (await res.json()) as CreatedProject;
      if (iconValue.iconType === 'image' && iconValue.imageBlob) {
        createdProjectRef.current = created;
        setCreatedProject(created);
        await uploadProjectIcon(created, iconValue.imageBlob, iconValue.imageFilename);
        return;
      }

      finalizeProjectCreation(created);
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Could not create project.';
      setErrorMessage(msg);
      setIsSubmitting(false);
    }
  };

  return (
    <div
      className="kb-create-project-scrim"
      data-testid="create-project-scrim"
      {...backdropDismissProps}
    >
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-label="Create project"
        data-testid="create-project-modal"
        className="kb-create-project-dialog"
      >
        <div className="kb-create-project-header">
          <h2 className="kb-create-project-title">Create Project</h2>
          <button
            type="button"
            aria-label="Close create project modal"
            className="kb-create-project-close"
            onClick={handleClose}
          >
            ✕
          </button>
        </div>

        <form
          onSubmit={(e) => {
            void handleSubmit(e);
          }}
          className="kb-create-project-form"
        >
          <EntityIconPicker
            entityKind="project"
            name={name}
            identifier={identifier}
            value={iconValue}
            onChange={(next) => {
              setIconValue(next);
              if (iconUploadError) {
                setIconUploadError(null);
              }
            }}
            disabled={isSubmitting}
          />

          <div className="kb-create-project-field">
            <label
              htmlFor="create-project-name"
              className="kb-create-project-label"
            >
              Project Name
            </label>
            <input
              ref={nameInputRef}
              id="create-project-name"
              type="text"
              required
              maxLength={120}
              placeholder="e.g. Platform Security"
              value={name}
              disabled={isSubmitting || createdProject !== null}
              onChange={(e) => {
                handleNameChange(e.target.value);
              }}
              className="kb-create-project-input"
            />
          </div>

          <div className="kb-create-project-field">
            <div className="kb-create-project-label-row">
              <label
                htmlFor="create-project-identifier"
                className="kb-create-project-label"
              >
                Project Key
              </label>
              <FieldHelpHint
                title="Project Key"
                summary="Uppercase alphanumeric prefix used for all work item keys (e.g. KAN-123)."
                validValues={['2 to 10 uppercase characters starting with a letter']}
                docHref="/docs/studio-configuration-reference#project-studio-configuration-table"
                testId="create-project-key-help"
                forControlId="create-project-identifier"
              />
            </div>
            <input
              id="create-project-identifier"
              type="text"
              required
              maxLength={10}
              placeholder="e.g. SEC"
              value={identifier}
              disabled={isSubmitting || createdProject !== null}
              onChange={(e) => {
                handleIdentifierChange(e.target.value);
              }}
              className="kb-create-project-input kb-create-project-input-mono"
            />
          </div>

          <div className="kb-create-project-field">
            <label
              htmlFor="create-project-description"
              className="kb-create-project-label"
            >
              Description (Markdown)
            </label>
            <textarea
              id="create-project-description"
              rows={3}
              placeholder="Project goals, scope, and notes..."
              value={description}
              disabled={isSubmitting || createdProject !== null}
              onChange={(e) => {
                setDescription(e.target.value);
              }}
              className="kb-create-project-textarea"
            />
          </div>

          <label
            htmlFor="create-project-modules"
            className="kb-create-project-checkbox-row"
          >
            <input
              id="create-project-modules"
              type="checkbox"
              checked={modulesEnabled}
              disabled={isSubmitting || createdProject !== null}
              onChange={(e) => {
                setModulesEnabled(e.target.checked);
              }}
            />
            <span>Enable project modules</span>
          </label>

          <div className="kb-create-project-checkbox-row-wrap">
            <label
              htmlFor="create-project-skip-loaded-seq"
              className="kb-create-project-checkbox-row"
            >
              <input
                id="create-project-skip-loaded-seq"
                data-testid="create-project-skip-loaded-seq"
                type="checkbox"
                checked={skipLoadedSeq}
                disabled={isSubmitting || createdProject !== null}
                onChange={(e) => {
                  setSkipLoadedSeqTouched(true);
                  setSkipLoadedSeq(e.target.checked);
                }}
              />
              <span>Agent-Safe Sequence Numbering (skip 13, 69, 88, 404, 420, 666, 1337, 1488)</span>
            </label>
            <FieldHelpHint
              title="Agent-Safe Sequence Numbering"
              summary="Skips culturally or technically ambiguous sequence numbers (13, 69, 88, 404, 420, 666, 1337, 1488) when creating new tickets."
              defaultValue="Enabled (true)"
              docHref="/docs/studio-configuration-reference#setting-by-setting-technical-paragraphs-workspace-settings"
              testId="create-proj-skip-seq-help"
              forControlId="create-project-skip-loaded-seq"
            />
          </div>

          {errorMessage && (
            <div
              role="alert"
              data-testid="create-project-error"
              className="kb-create-project-error"
            >
              {errorMessage}
            </div>
          )}

          {createdProject && iconUploadError && (
            <div
              role="alert"
              data-testid="create-project-icon-error"
              className="kb-create-project-icon-alert"
            >
              <p className="kb-create-project-icon-alert-msg">
                Project <strong>{createdProject.identifier}</strong> was created, but icon upload failed:{' '}
                {iconUploadError}
              </p>
              <div className="kb-create-project-icon-alert-actions">
                {(() => {
                  const pendingBlob = iconValue.imageBlob;
                  return pendingBlob ? (
                    <button
                      type="button"
                      className="kb-create-project-retry-btn"
                      data-testid="create-project-retry-icon-btn"
                      disabled={isSubmitting}
                      onClick={() => {
                        void uploadProjectIcon(
                          createdProject,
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
                  className="kb-create-project-continue-btn"
                  data-testid="create-project-continue-letters-btn"
                  disabled={isSubmitting}
                  onClick={() => {
                    finalizeProjectCreation(createdProject);
                  }}
                >
                  Continue with Letters
                </button>
              </div>
            </div>
          )}

          <div className="kb-create-project-actions">
            <button
              type="submit"
              disabled={isSubmitting}
              data-testid="create-project-submit"
              className="kb-create-project-submit-btn"
            >
              {isSubmitting
                ? 'Creating...'
                : createdProject
                  ? 'Retry Icon Upload'
                  : 'Create Project'}
            </button>
            <button
              type="button"
              className="kb-create-project-cancel-btn"
              onClick={handleClose}
              disabled={isSubmitting}
            >
              Cancel
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
