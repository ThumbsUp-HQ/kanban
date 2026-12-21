// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

/**
 * Create / Edit Public Share Link Modal (KAN-605).
 *
 * Workspace Admin / Server Admin governance modal supporting:
 * - Required preset name + optional internal admin note
 * - Enabled Views checklist intersected with project Standard -> Features toggles
 * - Default View selector strictly constrained to checked views with aria-live reassignment
 * - Granular Optional Content & Metadata switches (Comments, History, Reactions, People, Attachments, Descriptions, Fields)
 * - Public exposure warning Callout + mandatory acknowledgement checkbox
 * - Transparent WebSudoModalHost AAL2 step-up replay via `apiFetch`
 */

import React, { useEffect, useMemo, useRef, useState, type JSX, type SyntheticEvent } from 'react';
import { isAal2StepUpCancelled } from '../../api/client';
import { Callout } from '../../components/ui/Callout';
import { FieldHelpHint } from '../../components/help/FieldHelpHint';
import { StudioDocLink } from '../../components/help/StudioDocLink';
import { useAal2DirtyKeepalive } from '../../components/help/WebSudoModalHost';
import { isTopLevelOverlayOpen, useBackdropDismiss } from '../../hooks/useBackdropDismiss';
import type { ProjectEffectiveFeatures } from '../feature-toggles/featureToggles';
import {
  DEFAULT_PUBLIC_SHARE_METADATA_POLICY,
  PUBLIC_SHARE_VIEW_CATALOG,
  createProjectPublicShare,
  getPublicViewLabel,
  isViewAvailableInProjectFeatures,
  updateProjectPublicShare,
  type PublicShareAdminItem,
  type PublicShareMetadataPolicy,
  type PublicShareViewKey,
} from '../public-share/publicShareApi';
import './CreatePublicShareModal.css';

export interface CreatePublicShareModalProps {
  readonly isOpen: boolean;
  readonly projectKey: string;
  readonly effectiveFeatures?: Partial<ProjectEffectiveFeatures> | null | undefined;
  readonly editingShare?: PublicShareAdminItem | null | undefined;
  readonly onClose: () => void;
  readonly onSaved: (share: PublicShareAdminItem) => void;
}

interface MetadataSwitchSpec {
  readonly key: keyof PublicShareMetadataPolicy;
  readonly label: string;
  readonly description: string;
  readonly defaultLabel: string;
  readonly testId: string;
}

const OPTIONAL_CONTENT_SWITCHES: readonly MetadataSwitchSpec[] = [
  {
    key: 'show_comments',
    label: 'Comments',
    description: 'Expose read-only issue comments inside the ticket drawer.',
    defaultLabel: 'Default: OFF',
    testId: 'public-share-toggle-comments',
  },
  {
    key: 'show_history',
    label: 'Work History',
    description: 'Expose scrubbed, allowlisted issue activity history (never workflow gates).',
    defaultLabel: 'Default: OFF',
    testId: 'public-share-toggle-history',
  },
  {
    key: 'show_reactions',
    label: 'Reactions',
    description: 'Expose aggregate emoji reaction counts on comments (requires Comments ON).',
    defaultLabel: 'Default: OFF',
    testId: 'public-share-toggle-reactions',
  },
  {
    key: 'show_assignees',
    label: 'Assignees & People',
    description: 'Show assignee and author display names (never emails or internal IDs).',
    defaultLabel: 'Default: OFF',
    testId: 'public-share-toggle-assignees',
  },
  {
    key: 'show_attachments',
    label: 'Attachments',
    description: 'Serve active project attachments referenced in shared issues and docs.',
    defaultLabel: 'Default: OFF',
    testId: 'public-share-toggle-attachments',
  },
  {
    key: 'show_descriptions',
    label: 'Issue Descriptions',
    description: 'Display canonical Markdown descriptions on issues, modules, and project meta.',
    defaultLabel: 'Default: ON',
    testId: 'public-share-toggle-descriptions',
  },
  {
    key: 'show_fields',
    label: 'Labels, Priorities, Dates & Custom Fields',
    description: 'Display labels, priorities, dates, and static editable custom fields (never scripted).',
    defaultLabel: 'Default: ON',
    testId: 'public-share-toggle-fields',
  },
] as const;

const PUBLIC_SHARING_DOC_HREF =
  '/docs/zero-trust-security-and-access-visibility#public-project-sharing';

function computeInitialViews(
  editingShare: PublicShareAdminItem | null | undefined,
  effectiveFeatures: Partial<ProjectEffectiveFeatures> | null | undefined,
): PublicShareViewKey[] {
  if (editingShare && editingShare.shared_views.length > 0) {
    const allowed = editingShare.shared_views.filter((v) =>
      isViewAvailableInProjectFeatures(v, effectiveFeatures),
    );
    return allowed.length > 0 ? allowed : ['list'];
  }
  const defaults: PublicShareViewKey[] = ['list'];
  if (isViewAvailableInProjectFeatures('board', effectiveFeatures)) {
    defaults.push('board');
  }
  return defaults;
}

export function CreatePublicShareModal({
  isOpen,
  projectKey,
  effectiveFeatures,
  editingShare,
  onClose,
  onSaved,
}: CreatePublicShareModalProps): JSX.Element | null {
  const isEditMode = Boolean(editingShare);

  const resetKey = `${isOpen ? '1' : '0'}:${editingShare?.id ?? 'new'}:${JSON.stringify(effectiveFeatures ?? {})}`;
  const [prevResetKey, setPrevResetKey] = useState<string>(resetKey);

  const initialComputedViews = computeInitialViews(editingShare, effectiveFeatures);
  const initialPreferredDefault =
    editingShare && initialComputedViews.includes(editingShare.default_view)
      ? editingShare.default_view
      : initialComputedViews.includes('board')
        ? 'board'
        : (initialComputedViews[0] ?? 'list');

  const [name, setName] = useState<string>(editingShare?.name ?? '');
  const [description, setDescription] = useState<string>(editingShare?.description ?? '');
  const [sharedViews, setSharedViews] = useState<PublicShareViewKey[]>(initialComputedViews);
  const [defaultView, setDefaultView] = useState<PublicShareViewKey>(initialPreferredDefault);
  const [policy, setPolicy] = useState<PublicShareMetadataPolicy>(() =>
    editingShare
      ? { ...editingShare.metadata_policy }
      : { ...DEFAULT_PUBLIC_SHARE_METADATA_POLICY },
  );
  const [acknowledged, setAcknowledged] = useState<boolean>(Boolean(editingShare));
  const [liveAnnouncement, setLiveAnnouncement] = useState<string>('');
  const [isSubmitting, setIsSubmitting] = useState<boolean>(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const modalRef = useRef<HTMLDivElement | null>(null);

  if (resetKey !== prevResetKey) {
    setPrevResetKey(resetKey);
    if (isOpen) {
      setName(editingShare?.name ?? '');
      setDescription(editingShare?.description ?? '');
      setSharedViews(initialComputedViews);
      setDefaultView(initialPreferredDefault);
      setPolicy(
        editingShare
          ? { ...editingShare.metadata_policy }
          : { ...DEFAULT_PUBLIC_SHARE_METADATA_POLICY },
      );
      setAcknowledged(Boolean(editingShare));
      setLiveAnnouncement('');
      setErrorMsg(null);
      setIsSubmitting(false);
    }
  }

  useAal2DirtyKeepalive(isOpen && name.trim().length > 0);

  useEffect(() => {
    if (!isOpen) return;
    const handleKeyDown = (e: KeyboardEvent): void => {
      if (isTopLevelOverlayOpen() || document.querySelector('.kb-websudo-modal-backdrop')) {
        return;
      }
      if (e.key === 'Escape') {
        e.preventDefault();
        onClose();
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => {
      window.removeEventListener('keydown', handleKeyDown);
    };
  }, [isOpen, onClose]);

  const backdropDismissProps = useBackdropDismiss(onClose, {
    enabled: isOpen,
    shouldDismiss: () =>
      !isTopLevelOverlayOpen() && !document.querySelector('.kb-websudo-modal-backdrop'),
  });

  const checkedViewOptions = useMemo(
    () => PUBLIC_SHARE_VIEW_CATALOG.filter((opt) => sharedViews.includes(opt.key)),
    [sharedViews],
  );

  if (!isOpen) {
    return null;
  }

  const handleToggleView = (viewKey: PublicShareViewKey): void => {
    const isCurrentlyChecked = sharedViews.includes(viewKey);
    if (isCurrentlyChecked) {
      const nextViews = sharedViews.filter((v) => v !== viewKey);
      /* v8 ignore next */
      if (nextViews.length === 0) return;
      setSharedViews(nextViews);
      if (defaultView === viewKey) {
        const nextDefault = nextViews[0] ?? 'list';
        setDefaultView(nextDefault);
        setLiveAnnouncement(
          `Default view reassigned to ${getPublicViewLabel(nextDefault)} because ${getPublicViewLabel(viewKey)} was unchecked.`,
        );
      }
    } else {
      const nextSet = new Set<PublicShareViewKey>([...sharedViews, viewKey]);
      const ordered = PUBLIC_SHARE_VIEW_CATALOG.map((v) => v.key).filter((k) => nextSet.has(k));
      setSharedViews(ordered);
    }
  };

  const handleTogglePolicy = (key: keyof PublicShareMetadataPolicy): void => {
    setPolicy((prev) => {
      const nextVal = !prev[key];
      if (key === 'show_comments' && !nextVal) {
        return { ...prev, show_comments: false, show_reactions: false };
      }
      return { ...prev, [key]: nextVal };
    });
  };

  const canSubmit =
    !isSubmitting &&
    name.trim().length > 0 &&
    sharedViews.length > 0 &&
    sharedViews.includes(defaultView) &&
    (isEditMode || acknowledged);

  const handleSubmit = (e: SyntheticEvent): void => {
    e.preventDefault();
    /* v8 ignore next */
    if (!canSubmit) return;

    void (async () => {
      setIsSubmitting(true);
      setErrorMsg(null);
      try {
        const sanitizedPolicy: PublicShareMetadataPolicy = {
          ...policy,
          show_reactions: policy.show_comments ? policy.show_reactions : false,
        };
        let saved: PublicShareAdminItem;
        if (editingShare) {
          saved = await updateProjectPublicShare(projectKey, editingShare.id, {
            name: name.trim(),
            description: description.trim() ? description.trim() : null,
            shared_views: sharedViews,
            default_view: defaultView,
            metadata_policy: sanitizedPolicy,
          });
        } else {
          saved = await createProjectPublicShare(projectKey, {
            name: name.trim(),
            description: description.trim() ? description.trim() : null,
            shared_views: sharedViews,
            default_view: defaultView,
            metadata_policy: sanitizedPolicy,
            acknowledged_public_exposure: true,
          });
        }
        onSaved(saved);
        onClose();
      } catch (err: unknown) {
        if (isAal2StepUpCancelled(err)) {
          setIsSubmitting(false);
          return;
        }
        const errObj = err as { message?: string; detail?: string };
        setErrorMsg(
          errObj.detail ?? errObj.message ?? 'Failed to save public share link. Please try again.',
        );
      } finally {
        setIsSubmitting(false);
      }
    })();
  };

  return (
    <div
      className="kb-public-share-modal-backdrop"
      data-testid="create-public-share-backdrop"
      {...backdropDismissProps}
    >
      <div
        ref={modalRef}
        className="kb-public-share-modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby="public-share-modal-title"
        data-testid="create-public-share-modal"
      >
        <header className="kb-public-share-modal__header">
          <div className="kb-public-share-modal__title-wrap">
            <h2 id="public-share-modal-title" className="kb-public-share-modal__title">
              {isEditMode ? `Edit Public Share: ${editingShare?.name ?? ''}` : 'Create Public Share Link'}
            </h2>
            <StudioDocLink
              href={PUBLIC_SHARING_DOC_HREF}
              label="Public Sharing Security Guide ->"
              testId="public-share-modal-doc-link"
            />
          </div>
          <button
            type="button"
            className="kb-public-share-modal__close"
            aria-label="Close public share modal"
            data-testid="create-public-share-close-btn"
            onClick={onClose}
          >
            x
          </button>
        </header>

        <form className="kb-public-share-modal__form" onSubmit={handleSubmit}>
          <div className="kb-public-share-modal__body">
            {errorMsg && (
              <div
                className="kb-public-share-modal__error"
                role="alert"
                data-testid="create-public-share-error"
              >
                {errorMsg}
              </div>
            )}

            <Callout
              variant="warning"
              title="Unauthenticated Public Access Warning"
              testId="public-share-warning-callout"
            >
              Anyone holding this URL can read all existing and future matching items across the
              enabled views without signing in, until the link is revoked. Emails, principal UUIDs,
              workflow gates, private views, and scripted custom fields are never exposed.
            </Callout>

            {/* Preset Name & Internal Note */}
            <div className="kb-public-share-modal__section">
              <div className="kb-public-share-modal__field">
                <div className="kb-public-share-modal__label-row">
                  <label htmlFor="public-share-name-input" className="kb-public-share-modal__label">
                    Preset Name
                  </label>
                  <FieldHelpHint
                    title="Public Share Preset Name"
                    summary="Human-readable label identifying this share link in Project Settings (1-80 characters). Unique among active shares for this project."
                    example="Public Roadmap"
                    docHref={PUBLIC_SHARING_DOC_HREF}
                    forControlId="public-share-name-input"
                    testId="public-share-name-help"
                  />
                </div>
                <input
                  id="public-share-name-input"
                  type="text"
                  maxLength={80}
                  required
                  className="kb-input"
                  data-testid="public-share-name-input"
                  placeholder="e.g. Public Roadmap, Q3 Customer Board"
                  value={name}
                  onChange={(e) => {
                    setName(e.target.value);
                  }}
                />
              </div>

              <div className="kb-public-share-modal__field">
                <label
                  htmlFor="public-share-description-input"
                  className="kb-public-share-modal__label"
                >
                  Internal Admin Note (optional, never shown publicly)
                </label>
                <input
                  id="public-share-description-input"
                  type="text"
                  maxLength={280}
                  className="kb-input"
                  data-testid="public-share-description-input"
                  placeholder="Who this URL was shared with or why it exists"
                  value={description}
                  onChange={(e) => {
                    setDescription(e.target.value);
                  }}
                />
              </div>
            </div>

            {/* Enabled Views Checklist */}
            <fieldset
              className="kb-public-share-modal__fieldset"
              data-testid="public-share-views-group"
            >
              <legend className="kb-public-share-modal__legend">
                Enabled Views ({sharedViews.length} selected)
              </legend>
              <div className="kb-public-share-modal__label-row">
                <span className="kb-public-share-modal__label">View Availability Policy</span>
                <FieldHelpHint
                  title="Enabled Views"
                  summary="Choose which read-only project views visitors can open. Views disabled under Standard -> Features remain unavailable until re-enabled."
                  defaultValue="Board + List"
                  docHref={PUBLIC_SHARING_DOC_HREF}
                  tabbable={true}
                  testId="public-share-views-help"
                />
              </div>
              <p className="kb-public-share-modal__hint">
                Select which read-only project views this link exposes. Views disabled in Standard
                -&gt; Features cannot be shared until re-enabled.
              </p>
              <div className="kb-public-share-modal__views-grid">
                {PUBLIC_SHARE_VIEW_CATALOG.map((opt) => {
                  const featureAvailable = isViewAvailableInProjectFeatures(
                    opt.key,
                    effectiveFeatures,
                  );
                  const isChecked = sharedViews.includes(opt.key);
                  const isLastChecked = isChecked && sharedViews.length === 1;
                  const isDisabled = !featureAvailable || isLastChecked;

                  return (
                    <label
                      key={opt.key}
                      htmlFor={`public-share-view-${opt.key}`}
                      className={`kb-public-share-modal__view-option ${
                        isChecked ? 'kb-public-share-modal__view-option--checked' : ''
                      } ${!featureAvailable ? 'kb-public-share-modal__view-option--unavailable' : ''}`}
                      data-testid={`public-share-view-option-${opt.key}`}
                    >
                      <input
                        id={`public-share-view-${opt.key}`}
                        type="checkbox"
                        className="kb-public-share-modal__checkbox"
                        data-testid={`public-share-view-checkbox-${opt.key}`}
                        checked={isChecked}
                        disabled={isDisabled}
                        onChange={() => {
                          handleToggleView(opt.key);
                        }}
                      />
                      <span className="kb-public-share-modal__view-meta">
                        <span className="kb-public-share-modal__view-label-row">
                          <span className="kb-public-share-modal__view-label">{opt.label}</span>
                          {!featureAvailable && (
                            <span
                              className="kb-public-share-modal__disabled-badge"
                              data-testid={`public-share-view-disabled-${opt.key}`}
                            >
                              Disabled in Features
                            </span>
                          )}
                          {isLastChecked && featureAvailable && (
                            <span className="kb-public-share-modal__locked-badge">Required</span>
                          )}
                        </span>
                        <span className="kb-public-share-modal__view-desc">{opt.description}</span>
                      </span>
                    </label>
                  );
                })}
              </div>
            </fieldset>

            {/* Default View Selector */}
            <div className="kb-public-share-modal__section">
              <div className="kb-public-share-modal__field">
                <div className="kb-public-share-modal__label-row">
                  <label
                    htmlFor="public-share-default-view-select"
                    className="kb-public-share-modal__label"
                  >
                    Default Landing View
                  </label>
                  <FieldHelpHint
                    title="Default Landing View"
                    summary="The initial view visitors land on when opening /share/<token>. Restricted to views enabled above."
                    defaultValue="Board (or Issues List)"
                    docHref={PUBLIC_SHARING_DOC_HREF}
                    forControlId="public-share-default-view-select"
                    testId="public-share-default-view-help"
                  />
                </div>
                <select
                  id="public-share-default-view-select"
                  className="kb-select"
                  data-testid="public-share-default-view-select"
                  value={defaultView}
                  onChange={(e) => {
                    setDefaultView(e.target.value as PublicShareViewKey);
                    setLiveAnnouncement('');
                  }}
                >
                  {checkedViewOptions.map((opt) => (
                    <option key={opt.key} value={opt.key}>
                      {opt.label}
                    </option>
                  ))}
                </select>
                <div
                  className="kb-public-share-modal__live-note"
                  role="status"
                  aria-live="polite"
                  data-testid="public-share-default-live"
                >
                  {liveAnnouncement}
                </div>
              </div>
            </div>

            {/* Optional Content & Metadata Switches */}
            <fieldset
              className="kb-public-share-modal__fieldset"
              data-testid="public-share-policy-group"
            >
              <legend className="kb-public-share-modal__legend">
                Optional Content &amp; Metadata Disclosure
              </legend>
              <div className="kb-public-share-modal__label-row">
                <span className="kb-public-share-modal__label">Metadata &amp; Content Policy</span>
                <FieldHelpHint
                  title="Metadata & Content Policy"
                  summary="Controls which issue sections are exposed publicly. Comments, work history, reactions, assignees, and attachments default OFF and are scrubbed server-side."
                  defaultValue="Descriptions & Fields ON; Sensitive sections OFF"
                  docHref={PUBLIC_SHARING_DOC_HREF}
                  tabbable={true}
                  testId="public-share-policy-help"
                />
              </div>
              <p className="kb-public-share-modal__hint">
                Sensitive sections default OFF. Disabled sections are omitted from both the public
                API payloads and the viewer DOM.
              </p>
              <div className="kb-public-share-modal__switches">
                {OPTIONAL_CONTENT_SWITCHES.map((spec) => {
                  const isReactionsLocked = spec.key === 'show_reactions' && !policy.show_comments;
                  const checked = isReactionsLocked ? false : policy[spec.key];
                  return (
                    <div
                      key={spec.key}
                      className={`kb-public-share-modal__switch-row ${
                        isReactionsLocked ? 'kb-public-share-modal__switch-row--disabled' : ''
                      }`}
                    >
                      <div className="kb-public-share-modal__switch-info">
                        <div className="kb-public-share-modal__switch-title-row">
                          <span
                            id={`label-${spec.testId}`}
                            className="kb-public-share-modal__switch-label"
                          >
                            {spec.label}
                          </span>
                          <span className="kb-public-share-modal__default-tag">
                            {spec.defaultLabel}
                          </span>
                        </div>
                        <p className="kb-public-share-modal__switch-desc">{spec.description}</p>
                      </div>
                      <button
                        type="button"
                        role="switch"
                        aria-checked={checked}
                        aria-labelledby={`label-${spec.testId}`}
                        disabled={isReactionsLocked}
                        data-testid={spec.testId}
                        className="kb-public-share-switch"
                        onClick={() => {
                          handleTogglePolicy(spec.key);
                        }}
                      >
                        <span className="kb-public-share-switch__track" aria-hidden="true">
                          <span className="kb-public-share-switch__thumb" />
                        </span>
                      </button>
                    </div>
                  );
                })}
              </div>
            </fieldset>

            {/* Mandatory Acknowledgement Checkbox */}
            {!isEditMode && (
              <label
                htmlFor="public-share-ack-checkbox"
                className="kb-public-share-modal__ack-row"
              >
                <input
                  id="public-share-ack-checkbox"
                  type="checkbox"
                  className="kb-public-share-modal__checkbox"
                  data-testid="public-share-ack-checkbox"
                  checked={acknowledged}
                  onChange={(e) => {
                    setAcknowledged(e.target.checked);
                  }}
                />
                <span>
                  I understand that all existing and future matching items in this project will be
                  publicly readable without authentication until this share link is revoked.
                </span>
              </label>
            )}
          </div>

          <footer className="kb-public-share-modal__footer">
            <button
              type="button"
              className="kb-btn kb-btn-secondary"
              data-testid="create-public-share-cancel-btn"
              onClick={onClose}
            >
              Cancel
            </button>
            <button
              type="submit"
              className="kb-btn kb-btn-primary"
              data-testid="create-public-share-submit-btn"
              disabled={!canSubmit}
            >
              {isSubmitting
                ? isEditMode
                  ? 'Saving...'
                  : 'Creating...'
                : isEditMode
                  ? 'Save Share Settings'
                  : 'Create Public Share Link'}
            </button>
          </footer>
        </form>
      </div>
    </div>
  );
}
