import React, { useState, useEffect, useRef, useCallback, useMemo, type JSX } from 'react';
import type { IssueItem } from './viewsApi';
import { saveDraft } from '../drafts/draftsStore';
import {
  fetchProjectCustomFields,
  type CustomFieldDefinition,
  type SelectOptionConfig,
} from '../custom-fields/api';
import { useFocusTrap } from '../drawer/useFocusTrap';
import { AdvancedSection } from '../../ui/AdvancedSection';
import { StudioDocLink } from '../../components/help/StudioDocLink';
import { useOptionalShellPanels } from '../../app/shellPanels';
import {
  isTopLevelOverlayOpen,
  useBackdropDismiss,
} from '../../hooks/useBackdropDismiss';
import './filterBulk.css';

export interface QuickCreateIssueModalProps {
  isOpen: boolean;
  onClose: () => void;
  onCreate: (newIssue: Partial<IssueItem>) => Promise<Partial<IssueItem> | undefined> | Partial<IssueItem> | undefined;
  projectKey: string;
  modulesEnabled?: boolean;
  defaultStateId?: string | undefined;
  defaultPrioritySlug?: string;
  defaultModuleIds?: string[];
  defaultDueDate?: string;
  defaultParentKey?: string;
  defaultAdvancedOpen?: boolean;
  states?: { id: string; name: string; group?: string; color_hex?: string | null; is_default?: boolean }[];
  modules?: { id: string; name: string; emoji?: string }[];
  customFieldDefinitions?: CustomFieldDefinition[];
  onOpenPeek?: (issueKey: string) => void;
}

interface PostCreateState {
  key: string;
  summary: string;
  isDraft: boolean;
  draftId?: string;
}

export function QuickCreateIssueModal({
  isOpen,
  onClose,
  onCreate,
  projectKey,
  modulesEnabled = true,
  defaultStateId,
  defaultPrioritySlug = 'medium',
  defaultModuleIds = [],
  defaultDueDate,
  defaultParentKey,
  defaultAdvancedOpen,
  states,
  modules,
  customFieldDefinitions,
  onOpenPeek,
}: QuickCreateIssueModalProps): JSX.Element | null {
  const resolvedInitialStateId = useMemo(() => {
    if (defaultStateId) {
      return defaultStateId;
    }
    if (states && states.length > 0) {
      const def = states.find((s) => s.is_default);
      if (def) return def.id;
      const unstarted = states.find((s) => s.group === 'unstarted');
      if (unstarted) return unstarted.id;
      return states[0]?.id ?? 'state-todo';
    }
    return 'state-todo';
  }, [defaultStateId, states]);

  const [summary, setSummary] = useState('');
  const [description, setDescription] = useState('');
  const [prevSyncedDefaultStateId, setPrevSyncedDefaultStateId] = useState(defaultStateId);
  const [prevSyncedIsOpen, setPrevSyncedIsOpen] = useState(isOpen);
  const [stateId, setStateId] = useState(resolvedInitialStateId);

  if (prevSyncedDefaultStateId !== defaultStateId || (!prevSyncedIsOpen && isOpen)) {
    setPrevSyncedDefaultStateId(defaultStateId);
    setPrevSyncedIsOpen(isOpen);
    setStateId(resolvedInitialStateId);
  }
  const [prioritySlug, setPrioritySlug] = useState(defaultPrioritySlug);
  const [selectedModuleIds, setSelectedModuleIds] = useState<string[]>(
    modulesEnabled ? defaultModuleIds : [],
  );
  const [dueDate, setDueDate] = useState(defaultDueDate ?? '');
  const [parentKey, setParentKey] = useState(defaultParentKey ?? '');
  const [fetchedCustomFields, setFetchedCustomFields] = useState<CustomFieldDefinition[]>([]);
  const [customFieldValues, setCustomFieldValues] = useState<Record<string, unknown>>({});
  const [isDraft, setIsDraft] = useState(false);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [submitError, setSubmitError] = useState<string | null>(null);
  const [postCreateData, setPostCreateData] = useState<PostCreateState | null>(null);

  useEffect(() => {
    if (!isOpen || !projectKey || customFieldDefinitions !== undefined) {
      return;
    }
    let isMounted = true;
    async function loadCustomFields(): Promise<void> {
      try {
        const defs = await fetchProjectCustomFields(projectKey);
        if (isMounted) {
          setFetchedCustomFields(defs);
        }
      } catch {
        // Offline or unit-test environment without mocked fetch
      }
    }
    void loadCustomFields();
    return () => {
      isMounted = false;
    };
  }, [isOpen, projectKey, customFieldDefinitions]);

  const modalCustomFields = useMemo(() => {
    const source = customFieldDefinitions ?? fetchedCustomFields;
    return source
      .filter(
        (d) =>
          d.field_kind === 'editable' &&
          d.is_enabled &&
          d.show_in_create_modal !== false,
      )
      .slice()
      .sort((a, b) => (a.sort_order ?? 0) - (b.sort_order ?? 0));
  }, [customFieldDefinitions, fetchedCustomFields]);

  const requiredModalFields = useMemo(
    () => modalCustomFields.filter((d) => Boolean(d.is_required)),
    [modalCustomFields],
  );
  const optionalModalFields = useMemo(
    () => modalCustomFields.filter((d) => !d.is_required),
    [modalCustomFields],
  );

  const filledOptionalCustomCount = useMemo(() => {
    let count = 0;
    for (const def of optionalModalFields) {
      const val = customFieldValues[def.slug];
      if (
        val !== undefined &&
        val !== null &&
        val !== '' &&
        !(Array.isArray(val) && val.length === 0)
      ) {
        count += 1;
      }
    }
    return count;
  }, [optionalModalFields, customFieldValues]);

  const activeAdvancedCount =
    (selectedModuleIds.length > 0 ? 1 : 0) +
    (dueDate ? 1 : 0) +
    (parentKey.trim() ? 1 : 0) +
    filledOptionalCustomCount;
  const hasAdvancedContent =
    activeAdvancedCount > 0 || defaultModuleIds.length > 0;

  const summaryInputRef = useRef<HTMLInputElement>(null);
  const descriptionInputRef = useRef<HTMLTextAreaElement>(null);
  const modalContainerRef = useRef<HTMLDivElement>(null);
  const openerRef = useRef<HTMLElement | null>(null);

  // Capture triggering opener element upon open
  useEffect(() => {
    if (isOpen) {
      const active = document.activeElement as HTMLElement | null;
      if (active && active !== document.body && !modalContainerRef.current?.contains(active)) {
        openerRef.current = active;
      }
    }
  }, [isOpen]);

  const shellPanels = useOptionalShellPanels();
  const isHelpDrawerOpen = shellPanels?.activePanel?.id === 'help';

  const handleClose = useCallback((): void => {
    const opener = openerRef.current;
    onClose();
    if (opener && document.contains(opener)) {
      opener.focus();
    }
  }, [onClose]);

  const handleEscapeClose = useCallback((): void => {
    setPostCreateData(null);
    handleClose();
  }, [handleClose]);

  // Enforce cyclic focus trap while open, yielding when HelpDrawer is active above modal
  useFocusTrap(isOpen && !isHelpDrawerOpen, modalContainerRef, {
    autoFocus: true,
    initialFocusRef: postCreateData ? undefined : summaryInputRef,
    onEscape: handleEscapeClose,
  });

  // Restore focus if unmounted while open
  useEffect(() => {
    return () => {
      const opener = openerRef.current;
      if (opener && document.contains(opener)) {
        opener.focus();
      }
    };
  }, []);

  // Restore focus when transitioning from open to closed
  const prevIsOpen = useRef(isOpen);
  useEffect(() => {
    if (prevIsOpen.current && !isOpen) {
      const opener = openerRef.current;
      if (opener && document.contains(opener)) {
        opener.focus();
      }
    }
    prevIsOpen.current = isOpen;
  }, [isOpen]);

  // Focus input on open or when resetting to form
  useEffect(() => {
    if (isOpen && !postCreateData) {
      const timer = setTimeout(() => {
        summaryInputRef.current?.focus();
      }, 50);
      return () => { clearTimeout(timer); };
    }
  }, [isOpen, postCreateData]);

  // Listen for custom event 'kb:create-issue'
  useEffect(() => {
    const handleCustomCreate = (): void => {
      // Triggered by external buttons / CommandPalette
    };
    window.addEventListener('kb:create-issue', handleCustomCreate);
    return () => {
      window.removeEventListener('kb:create-issue', handleCustomCreate);
    };
  }, []);

  const handleDone = useCallback((): void => {
    setSummary('');
    setDescription('');
    if (summaryInputRef.current) {
      summaryInputRef.current.value = '';
    }
    if (descriptionInputRef.current) {
      descriptionInputRef.current.value = '';
    }
    setDueDate('');
    setParentKey('');
    setCustomFieldValues({});
    setIsDraft(false);
    setPostCreateData(null);
    handleClose();
  }, [handleClose]);

  const postCreateBackdropProps = useBackdropDismiss(handleDone, {
    enabled: isOpen && postCreateData !== null,
    backdropRef: modalContainerRef,
    shouldDismiss: () => !isTopLevelOverlayOpen(),
  });

  const mainBackdropProps = useBackdropDismiss(handleClose, {
    enabled: isOpen && postCreateData === null,
    backdropRef: modalContainerRef,
    shouldDismiss: () => !isSubmitting && !isTopLevelOverlayOpen(),
  });

  // Sync programmatic .value and native input/change events for automation / DevTools fill()
  useEffect(() => {
    if (!isOpen) return;
    const summaryEl = summaryInputRef.current;
    const descEl = descriptionInputRef.current;

    const handleSummaryNative = (): void => {
      setSummary(summaryEl ? summaryEl.value : '');
    };
    const handleDescNative = (): void => {
      setDescription(descEl ? descEl.value : '');
    };

    summaryEl?.addEventListener('input', handleSummaryNative);
    summaryEl?.addEventListener('change', handleSummaryNative);
    descEl?.addEventListener('input', handleDescNative);
    descEl?.addEventListener('change', handleDescNative);

    return () => {
      summaryEl?.removeEventListener('input', handleSummaryNative);
      summaryEl?.removeEventListener('change', handleSummaryNative);
      descEl?.removeEventListener('input', handleDescNative);
      descEl?.removeEventListener('change', handleDescNative);
    };
  }, [isOpen]);

  if (!isOpen) {
    return null;
  }

  const handleCreateAnother = (): void => {
    setSummary('');
    setDescription('');
    if (summaryInputRef.current) {
      summaryInputRef.current.value = '';
    }
    if (descriptionInputRef.current) {
      descriptionInputRef.current.value = '';
    }
    setDueDate('');
    setParentKey('');
    setCustomFieldValues({});
    setIsDraft(false);
    setPostCreateData(null);
  };

  const handleViewIssue = (): void => {
    if (postCreateData?.isDraft) {
      if (typeof window !== 'undefined') {
        window.location.href = '/drafts';
      }
    } else if (postCreateData?.key) {
      if (onOpenPeek) {
        onOpenPeek(postCreateData.key);
      } else if (typeof window !== 'undefined') {
        const url = new URL(window.location.href);
        url.searchParams.set('peek', postCreateData.key);
        window.history.pushState({}, '', url.toString());
        window.dispatchEvent(new PopStateEvent('popstate'));
      }
    }
    handleDone();
  };

  const setCustomFieldVal = (slug: string, val: unknown): void => {
    setCustomFieldValues((prev) => ({ ...prev, [slug]: val }));
  };

  const renderModalCustomFieldInput = (def: CustomFieldDefinition): JSX.Element => {
    const rawVal = Object.prototype.hasOwnProperty.call(customFieldValues, def.slug)
      ? customFieldValues[def.slug]
      : def.default_value;
    const meta = def.output_format_metadata;
    const inputId = `quick-create-cf-${def.slug}`;

    if (def.output_format === 'select') {
      const options = Array.isArray(meta.options)
        ? (meta.options as SelectOptionConfig[])
        : [];
      return (
        <div key={def.id} className="quick-create-input-group">
          <label htmlFor={inputId} className="quick-create-label">
            {def.name}
            {def.is_required ? ' *' : ''}
          </label>
          <select
            id={inputId}
            className="quick-create-select"
            value={typeof rawVal === 'string' ? rawVal : ''}
            onChange={(e) => {
              setCustomFieldVal(def.slug, e.target.value);
            }}
            data-testid={`quick-create-cf-${def.slug}`}
          >
            <option value="">Select {def.name}...</option>
            {options.map((opt) => (
              <option key={opt.value} value={opt.value}>
                {opt.label?.trim() ? opt.label : opt.value}
              </option>
            ))}
          </select>
        </div>
      );
    }

    if (def.output_format === 'multi_select') {
      const options = Array.isArray(meta.options)
        ? (meta.options as SelectOptionConfig[])
        : [];
      const selectedList = Array.isArray(rawVal)
        ? rawVal.filter((v): v is string => typeof v === 'string')
        : [];
      return (
        <div key={def.id} className="quick-create-input-group">
          <span className="quick-create-label">
            {def.name}
            {def.is_required ? ' *' : ''}
          </span>
          <div
            className="quick-create-cf-multi-list"
            role="group"
            aria-label={def.name}
            data-testid={`quick-create-cf-${def.slug}`}
          >
            {options.map((opt) => {
              const checked = selectedList.includes(opt.value);
              const label = opt.label?.trim() ? opt.label : opt.value;
              return (
                <label key={opt.value} className="quick-create-cf-multi-option">
                  <input
                    type="checkbox"
                    checked={checked}
                    onChange={(e) => {
                      const next = e.target.checked
                        ? [...selectedList, opt.value]
                        : selectedList.filter((v) => v !== opt.value);
                      setCustomFieldVal(def.slug, next);
                    }}
                    data-testid={`quick-create-cf-${def.slug}-${opt.value}`}
                  />
                  <span>{label}</span>
                </label>
              );
            })}
          </div>
        </div>
      );
    }

    if (def.output_format === 'boolean') {
      const trueLabel =
        typeof meta.true_label === 'string' && meta.true_label.trim()
          ? meta.true_label
          : 'Yes';
      return (
        <div key={def.id} className="quick-create-input-group">
          <label htmlFor={inputId} className="quick-create-draft-label">
            <input
              id={inputId}
              type="checkbox"
              className="quick-create-draft-checkbox"
              checked={rawVal === true}
              onChange={(e) => {
                setCustomFieldVal(def.slug, e.target.checked);
              }}
              data-testid={`quick-create-cf-${def.slug}`}
            />
            <span>
              {def.name} ({trueLabel}){def.is_required ? ' *' : ''}
            </span>
          </label>
        </div>
      );
    }

    if (def.output_format === 'date') {
      return (
        <div key={def.id} className="quick-create-input-group">
          <label htmlFor={inputId} className="quick-create-label">
            {def.name}
            {def.is_required ? ' *' : ''}
          </label>
          <input
            id={inputId}
            type="date"
            className="quick-create-input"
            value={typeof rawVal === 'string' ? rawVal : ''}
            onChange={(e) => {
              setCustomFieldVal(def.slug, e.target.value);
            }}
            data-testid={`quick-create-cf-${def.slug}`}
          />
        </div>
      );
    }

    if (def.output_format === 'number') {
      return (
        <div key={def.id} className="quick-create-input-group">
          <label htmlFor={inputId} className="quick-create-label">
            {def.name}
            {def.is_required ? ' *' : ''}
          </label>
          <input
            id={inputId}
            type="number"
            step="any"
            className="quick-create-input"
            value={
              typeof rawVal === 'number' || typeof rawVal === 'string'
                ? String(rawVal)
                : ''
            }
            onChange={(e) => {
              setCustomFieldVal(def.slug, e.target.value);
            }}
            data-testid={`quick-create-cf-${def.slug}`}
          />
        </div>
      );
    }

    const isUrl = def.output_format === 'url';
    const isMonospace = Boolean(meta.monospace);
    const placeholder =
      typeof meta.placeholder === 'string' && meta.placeholder.trim()
        ? meta.placeholder
        : isUrl
          ? 'https://...'
          : '';
    return (
      <div key={def.id} className="quick-create-input-group">
        <label htmlFor={inputId} className="quick-create-label">
          {def.name}
          {def.is_required ? ' *' : ''}
        </label>
        <input
          id={inputId}
          type={isUrl ? 'url' : 'text'}
          className={`quick-create-input ${isMonospace ? 'mono' : ''}`}
          placeholder={placeholder}
          value={typeof rawVal === 'string' ? rawVal : ''}
          onChange={(e) => {
            setCustomFieldVal(def.slug, e.target.value);
          }}
          data-testid={`quick-create-cf-${def.slug}`}
        />
      </div>
    );
  };

  const buildCustomFieldsForSubmit = (): {
    values: Record<string, unknown>;
    missingFieldName?: string;
  } => {
    const built: Record<string, unknown> = {};
    let firstMissing: string | undefined;

    for (const def of modalCustomFields) {
      const hasExplicit = Object.prototype.hasOwnProperty.call(customFieldValues, def.slug);
      const raw = hasExplicit ? customFieldValues[def.slug] : def.default_value;

      if (def.output_format === 'number') {
        if (raw === undefined || raw === null || raw === '') {
          if (def.is_required) firstMissing ??= def.name;
          continue;
        }
        const num =
          typeof raw === 'number'
            ? raw
            : typeof raw === 'string'
              ? Number(raw.trim())
              : NaN;
        if (!Number.isFinite(num)) {
          firstMissing ??= def.name;
          continue;
        }
        built[def.slug] = num;
        continue;
      }

      if (def.output_format === 'multi_select') {
        const arr = Array.isArray(raw)
          ? raw.filter((v): v is string => typeof v === 'string' && v.trim().length > 0)
          : [];
        if (arr.length === 0) {
          if (def.is_required) firstMissing ??= def.name;
          continue;
        }
        built[def.slug] = arr;
        continue;
      }

      if (def.output_format === 'boolean') {
        if (typeof raw === 'boolean') {
          built[def.slug] = raw;
        } else if (def.is_required) {
          built[def.slug] = false;
        }
        continue;
      }

      const strVal = typeof raw === 'string' ? raw.trim() : '';
      if (!strVal) {
        if (def.is_required) firstMissing ??= def.name;
        continue;
      }
      built[def.slug] = strVal;
    }
    return firstMissing ? { values: built, missingFieldName: firstMissing } : { values: built };
  };

  const handleSubmit = async (e: React.SyntheticEvent): Promise<void> => {
    e.preventDefault();
    const liveSummary = (summaryInputRef.current?.value ?? summary).trim();
    const liveDescription = (descriptionInputRef.current?.value ?? description).trim();
    if (!liveSummary || isSubmitting) return;

    const { values: builtCustomFields, missingFieldName } = buildCustomFieldsForSubmit();

    if (isDraft) {
      const draft = saveDraft({
        projectKey,
        summary: liveSummary,
        description: liveDescription || undefined,
        stateId,
        prioritySlug,
        moduleIds: modulesEnabled ? selectedModuleIds : undefined,
        customFields:
          Object.keys(builtCustomFields).length > 0 ? builtCustomFields : undefined,
      });

      setPostCreateData({
        key: 'Draft',
        summary: draft.summary,
        isDraft: true,
        draftId: draft.id,
      });
      return;
    }

    if (missingFieldName) {
      setSubmitError(`Required custom field '${missingFieldName}' must be set.`);
      return;
    }

    const matchedState = states?.find((s) => s.id === stateId);
    const payload: Partial<IssueItem> = {
      summary: liveSummary,
      state: matchedState
        ? {
            id: matchedState.id,
            name: matchedState.name,
            group: matchedState.group ?? 'unstarted',
            color_hex: (matchedState as { color_hex?: string | null }).color_hex ?? null,
          }
        : {
            id: stateId,
            name: stateId.includes('review')
              ? 'In Review'
              : stateId.includes('progress')
                ? 'In Progress'
                : stateId.includes('done')
                  ? 'Done'
                  : stateId.includes('cancel')
                    ? 'Cancelled'
                    : stateId.includes('todo')
                      ? 'Todo'
                      : 'Backlog',
            group:
              stateId.includes('review') || stateId.includes('progress')
                ? 'started'
                : stateId.includes('done')
                  ? 'completed'
                  : stateId.includes('cancel')
                    ? 'cancelled'
                    : stateId.includes('todo')
                      ? 'unstarted'
                      : 'backlog',
          },
      priority: {
        slug: prioritySlug,
        label: prioritySlug.charAt(0).toUpperCase() + prioritySlug.slice(1),
        emoji:
          prioritySlug === 'urgent'
            ? '🔥'
            : prioritySlug === 'high'
              ? '⚡'
              : prioritySlug === 'low'
                ? '🔽'
                : prioritySlug === 'none'
                  ? '➖'
                  : '🔹',
      },
    };

    if (liveDescription) {
      payload.description_markdown = liveDescription;
    }
    if (modulesEnabled) {
      payload.module_ids = selectedModuleIds;
    }
    if (dueDate) {
      payload.due_date = dueDate;
    }
    if (parentKey.trim()) {
      payload.parent = { key: parentKey.trim(), summary: '' };
    }
    if (Object.keys(builtCustomFields).length > 0) {
      payload.custom_fields = builtCustomFields;
    }

    setSubmitError(null);
    setIsSubmitting(true);
    try {
      const maybeResult = onCreate(payload);
      if (maybeResult instanceof Promise) {
        const res = await maybeResult;
        const resolvedKey =
          res && typeof res === 'object' && typeof res.key === 'string'
            ? res.key
            : `${projectKey}-NEW`;

        setPostCreateData({
          key: resolvedKey,
          summary: liveSummary,
          isDraft: false,
        });
      } else {
        const res = maybeResult;
        const resolvedKey =
          res && typeof res === 'object' && typeof res.key === 'string'
            ? res.key
            : `${projectKey}-NEW`;

        setPostCreateData({
          key: resolvedKey,
          summary: liveSummary,
          isDraft: false,
        });
      }
    } catch (err: unknown) {
      setSubmitError(
        err instanceof Error
          ? err.message
          : 'Network error: Failed to create issue. Your draft has been preserved.',
      );
    } finally {
      setIsSubmitting(false);
    }
  };

  // --------------------------------------------------------------------------
  // Post-Create "View Issue / Create Another / Done" Dialog
  // --------------------------------------------------------------------------
  if (postCreateData) {
    return (
      <div
        {...postCreateBackdropProps}
        ref={(el) => {
          modalContainerRef.current = el;
          postCreateBackdropProps.ref(el);
        }}
        className="quick-create-modal-overlay"
        role="dialog"
        aria-modal="true"
        aria-labelledby="quick-create-post-title"
        data-testid="quick-create-post-dialog"
      >
        <div className="quick-create-modal quick-create-modal--post">
          <div className="quick-create-header">
            <h2 id="quick-create-post-title" className="quick-create-title">
              {postCreateData.isDraft ? '✍️ Draft Saved' : '🎉 Work Item Created'}
            </h2>
            <button
              type="button"
              className="quick-create-close-btn"
              onClick={handleDone}
              aria-label="Close dialog"
              data-testid="quick-create-post-close-btn"
            >
              <svg
                viewBox="0 0 16 16"
                width="16"
                height="16"
                fill="none"
                stroke="currentColor"
                strokeWidth="2"
                strokeLinecap="round"
                strokeLinejoin="round"
                aria-hidden="true"
                focusable="false"
              >
                <line x1="3" y1="3" x2="13" y2="13" />
                <line x1="13" y1="3" x2="3" y2="13" />
              </svg>
            </button>
          </div>

          <div className="quick-create-post-body">
            <div className="quick-create-post-badge">
              <span className="mono quick-create-post-key">{postCreateData.key}</span>
              <span className="quick-create-post-summary">{postCreateData.summary}</span>
            </div>
            <p className="quick-create-post-desc">
              {postCreateData.isDraft
                ? 'Saved in Drafts (/drafts). You can resume or publish it to the board anytime.'
                : `Successfully created ${postCreateData.key} in ${projectKey}.`}
            </p>
          </div>

          <div className="quick-create-footer">
            <button
              type="button"
              className="quick-create-btn-cancel quick-create-btn-view"
              data-testid="post-create-view-btn"
              onClick={handleViewIssue}
            >
              View Issue
            </button>
            <button
              type="button"
              className="quick-create-btn-cancel quick-create-btn-another"
              data-testid="post-create-another-btn"
              onClick={handleCreateAnother}
            >
              Create Another
            </button>
            <button
              type="button"
              className="quick-create-btn-submit"
              data-testid="post-create-done-btn"
              onClick={handleDone}
            >
              Done
            </button>
          </div>
        </div>
      </div>
    );
  }

  // --------------------------------------------------------------------------
  // Main Quick Create Form
  // --------------------------------------------------------------------------
  return (
    <div
      {...mainBackdropProps}
      ref={(el) => {
        modalContainerRef.current = el;
        mainBackdropProps.ref(el);
      }}
      className="quick-create-modal-overlay"
      role="dialog"
      aria-modal="true"
      aria-labelledby="quick-create-title"
      data-testid="quick-create-modal"
    >
      <div className="quick-create-modal">
        <div className="quick-create-header">
          <h2 id="quick-create-title" className="quick-create-title">
            New Work Item in {projectKey}
          </h2>
          <div className="quick-create-header-actions">
            <StudioDocLink
              href="/docs/ticket-screen-and-work-item-features#quick-create-work-item-modal-c"
              title="Quick-Create Documentation"
              label="Quick-Create Guide ->"
              testId="quick-create-doc-link"
            />
            <button
              type="button"
              className="quick-create-close-btn"
              onClick={handleClose}
              aria-label="Close dialog"
              data-testid="quick-create-close-btn"
            >
              <svg
                viewBox="0 0 16 16"
                width="16"
                height="16"
                fill="none"
                stroke="currentColor"
                strokeWidth="2"
                strokeLinecap="round"
                strokeLinejoin="round"
                aria-hidden="true"
                focusable="false"
              >
                <line x1="3" y1="3" x2="13" y2="13" />
                <line x1="13" y1="3" x2="3" y2="13" />
              </svg>
            </button>
          </div>
        </div>

        <form
          onSubmit={(e) => {
            void handleSubmit(e);
          }}
          className="quick-create-form"
        >
          <div className="quick-create-input-group">
            <label htmlFor="quick-create-summary" className="quick-create-label">
              Summary
            </label>
            <input
              ref={summaryInputRef}
              id="quick-create-summary"
              type="text"
              className="quick-create-input"
              placeholder="What needs to be done?"
              value={summary}
              onChange={(e) => {
                setSummary(e.target.value);
              }}
              onInput={(e) => {
                setSummary((e.target as HTMLInputElement).value);
              }}
              required
              aria-invalid={Boolean(submitError)}
              aria-describedby={submitError ? 'quick-create-error-msg' : undefined}
            />
          </div>

          <div className="quick-create-input-group">
            <label
              htmlFor="quick-create-description"
              className="quick-create-label"
            >
              Description (Markdown)
            </label>
            <textarea
              ref={descriptionInputRef}
              id="quick-create-description"
              className="quick-create-textarea"
              placeholder="Add details, acceptance criteria, or Mermaid diagrams..."
              value={description}
              onChange={(e) => {
                setDescription(e.target.value);
              }}
              onInput={(e) => {
                setDescription((e.target as HTMLTextAreaElement).value);
              }}
            />
          </div>

          <div className="quick-create-row-fields">
            <div className="quick-create-input-group quick-create-input-group--flex1">
              <label htmlFor="quick-create-state" className="quick-create-label">
                State
              </label>
              <select
                id="quick-create-state"
                className="quick-create-select"
                value={stateId}
                onChange={(e) => {
                  setStateId(e.target.value);
                }}
              >
                {states && states.length > 0 ? (
                  states.map((s) => (
                    <option key={s.id} value={s.id}>
                      {s.name}{s.is_default ? ' (Default)' : ''}
                    </option>
                  ))
                ) : (
                  <>
                    <option value="state-backlog">Backlog</option>
                    <option value="state-todo">Todo (Default)</option>
                    <option value="state-in-progress">In Progress</option>
                    <option value="state-in-review">In Review</option>
                    <option value="state-done">Done</option>
                    <option value="state-canceled">Cancelled</option>
                  </>
                )}
              </select>
            </div>

            <div className="quick-create-input-group quick-create-input-group--flex1">
              <label
                htmlFor="quick-create-priority"
                className="quick-create-label"
              >
                Priority
              </label>
              <select
                id="quick-create-priority"
                className="quick-create-select"
                value={prioritySlug}
                onChange={(e) => {
                  setPrioritySlug(e.target.value);
                }}
              >
                <option value="urgent">🔥 Urgent</option>
                <option value="high">⚡ High</option>
                <option value="medium">🔹 Medium (Default)</option>
                <option value="low">🔽 Low</option>
                <option value="none">➖ None</option>
              </select>
            </div>
          </div>

          {requiredModalFields.length > 0 && (
            <div
              className="quick-create-custom-fields-primary"
              data-testid="quick-create-required-custom-fields"
            >
              {requiredModalFields.map((def) => renderModalCustomFieldInput(def))}
            </div>
          )}

          {/* Advanced Section: Progressive disclosure for secondary metadata (KB-ADVANCED-DISCLOSURE-02, KAN-368) */}
          <AdvancedSection
            title="Advanced Properties"
            summary="Module, parent issue, and schedule dates"
            testId="quick-create-advanced"
            defaultOpen={defaultAdvancedOpen ?? hasAdvancedContent}
            activeOverridesCount={activeAdvancedCount}
            hasErrors={Boolean(submitError)}
          >
            <div className="quick-create-advanced-grid">
              {modulesEnabled && (
                <div className="quick-create-input-group">
                  <label
                    htmlFor="quick-create-module"
                    className="quick-create-label"
                  >
                    Module
                  </label>
                  <select
                    id="quick-create-module"
                    className="quick-create-select"
                    value={selectedModuleIds[0] ?? ''}
                    onChange={(e) => {
                      setSelectedModuleIds(e.target.value ? [e.target.value] : []);
                    }}
                  >
                    <option value="">No Module</option>
                    {(modules ?? []).map((mod) => (
                      <option key={mod.id} value={mod.id}>
                        {`${mod.emoji ?? '🧩'} ${mod.name}`}
                      </option>
                    ))}
                  </select>
                </div>
              )}

              <div className="quick-create-row-fields">
                <div className="quick-create-input-group quick-create-input-group--flex1">
                  <label
                    htmlFor="quick-create-due-date"
                    className="quick-create-label"
                  >
                    Due Date
                  </label>
                  <input
                    id="quick-create-due-date"
                    type="date"
                    className="quick-create-input"
                    value={dueDate}
                    onChange={(e) => {
                      setDueDate(e.target.value);
                    }}
                  />
                </div>

                <div className="quick-create-input-group quick-create-input-group--flex1">
                  <label
                    htmlFor="quick-create-parent"
                    className="quick-create-label"
                  >
                    Parent Issue
                  </label>
                  <input
                    id="quick-create-parent"
                    type="text"
                    className="quick-create-input"
                    placeholder="e.g. KAN-100"
                    value={parentKey}
                    onChange={(e) => {
                      setParentKey(e.target.value);
                    }}
                  />
                </div>
              </div>

              {optionalModalFields.length > 0 && (
                <div
                  className="quick-create-custom-fields-optional"
                  data-testid="quick-create-optional-custom-fields"
                >
                  {optionalModalFields.map((def) => renderModalCustomFieldInput(def))}
                </div>
              )}
            </div>
          </AdvancedSection>

          {submitError && (
            <div
              id="quick-create-error-msg"
              className="quick-create-alert quick-create-alert--error"
              role="alert"
              data-testid="quick-create-error"
            >
              <span>⚠️ {submitError}</span>
            </div>
          )}

          {/* ✍️ Keep work-in-progress Draft Checkbox */}
          <div className="quick-create-draft-row">
            <label
              htmlFor="quick-create-draft"
              className="quick-create-draft-label"
              title="This will be saved in Drafts (/drafts) so you can finish and publish it later."
            >
              <input
                id="quick-create-draft"
                type="checkbox"
                className="quick-create-draft-checkbox"
                data-testid="quick-create-draft-checkbox"
                aria-label="Keep work-in-progress"
                checked={isDraft}
                onChange={(e) => {
                  setIsDraft(e.target.checked);
                }}
              />
              <span>✍️ Keep work-in-progress</span>
            </label>
          </div>

          <div className="quick-create-footer">
            <button
              type="button"
              className="quick-create-btn-cancel"
              onClick={handleClose}
              disabled={isSubmitting}
            >
              Cancel
            </button>
            <button
              type="submit"
              className="quick-create-btn-submit"
              data-testid="quick-create-submit-btn"
              disabled={!summary.trim() || isSubmitting}
              aria-busy={isSubmitting}
            >
              {isSubmitting ? 'Creating...' : isDraft ? 'Save Draft' : 'Create Work Item'}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
