// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import type { JSX } from 'react';
import React, { useCallback, useMemo, useRef, useState } from 'react';
import { QueryClientContext, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { EmojiHint } from '../../components/emoji/EmojiHint';
import { FieldHelpHint } from '../../components/help/FieldHelpHint';
import type { DocSectionHref } from '../docs-center/docsService';
import {
  executeCustomField,
  fetchIssueCustomFields,
  fetchProjectCustomFields,
  putIssueCustomFieldValue,
  qk,
  type CustomFieldDefinition,
  type CustomFieldExecutionResult,
  type SelectOptionConfig,
} from './api';
import { CustomFieldValue } from './CustomFieldValue';
import './custom-fields.css';

export interface CustomFieldsRailSectionProps {
  projectKey: string;
  issueKey: string;
  canEdit?: boolean;
  mode?: 'all' | 'editable' | 'scripted';
  initialValues?: Record<string, unknown> | null | undefined;
  onEditableValueChange?: ((slug: string, value: unknown) => void) | undefined;
}

const CUSTOM_FIELD_FORMAT_DOC_HREF: Readonly<Record<string, DocSectionHref>> = {
  text: '/docs/guide-custom-fields#text',
  number: '/docs/guide-custom-fields#number',
  badge: '/docs/guide-custom-fields#badge',
  severity_pill: '/docs/guide-custom-fields#severity-pill',
  url: '/docs/guide-custom-fields#url',
  markdown_snippet: '/docs/guide-custom-fields#markdown-snippet',
  json_table: '/docs/guide-custom-fields#json-table',
};

const DEFAULT_SCRIPTED_FIELD_DOC_HREF: DocSectionHref =
  '/docs/guide-custom-fields#all-seven-supported-output-formats-and-schemas';

function resolveScriptedFieldDocHref(outputFormat: string): DocSectionHref {
  return CUSTOM_FIELD_FORMAT_DOC_HREF[outputFormat] ?? DEFAULT_SCRIPTED_FIELD_DOC_HREF;
}

const ERROR_CODE_MAP: Record<string, string> = {
  SCRIPT_TIMEOUT: 'Timed out',
  SCRIPT_FUEL_EXHAUSTED: 'Compute limit reached',
  APPROVAL_REVOKED: 'Approval revoked - admin re-sign required',
  SANDBOX_UNAVAILABLE_IN_STANDALONE: 'Optional CLI Sandbox not enabled in single-container mode',
  WASM_BINARY_INVALID: 'Invalid WebAssembly module bytecode',
  WASM_RUNTIME_ERROR: 'WebAssembly execution error',
  COMPUTE_ERROR: 'Compute error',
};

function mapServerErrorCode(errorCode?: string): string {
  if (!errorCode) return 'Unavailable';
  return ERROR_CODE_MAP[errorCode] ?? 'Unavailable';
}

function isSafeHttpUrl(rawUrl: string): boolean {
  try {
    const parsed = new URL(rawUrl);
    return (
      (parsed.protocol === 'https:' || parsed.protocol === 'http:') &&
      !parsed.username &&
      !parsed.password
    );
  } catch {
    return false;
  }
}

/**
 * Properties-rail section for Editable & Scripted Custom Fields (S7.1, S6.2, KAN-577).
 * Unmounts when 0 matching definitions exist, renders editable fields as interactive
 * .prop-row controls (without 🧪 or ↻), and renders scripted fields with in-flight
 * deduplicated execution and 🧪 EmojiHint telemetry.
 */
function CustomFieldsRailSectionInner({
  projectKey,
  issueKey,
  canEdit = true,
  mode = 'all',
  initialValues,
  onEditableValueChange,
}: CustomFieldsRailSectionProps): JSX.Element | null {
  const queryClient = useQueryClient();
  const [inFlightFieldIds, setInFlightFieldIds] = useState<Set<string>>(new Set());
  const inFlightRef = useRef<Set<string>>(new Set());

  // Inline edit state for text / url / number editable fields
  const [editingFieldId, setEditingFieldId] = useState<string | null>(null);
  const [draftText, setDraftText] = useState('');
  const [fieldErrors, setFieldErrors] = useState<Record<string, string | undefined>>({});

  // Fallback projectKey resolution from issueKey (e.g. KANBA-1 -> KANBA)
  const resolvedProjectKey =
    projectKey && projectKey !== 'undefined'
      ? projectKey
      : issueKey.includes('-')
        ? (issueKey.split('-')[0] ?? '')
        : '';

  // Fetch project custom field definitions
  const { data: definitions = [] } = useQuery({
    queryKey: qk.customFields.project(resolvedProjectKey),
    queryFn: () => fetchProjectCustomFields(resolvedProjectKey),
    enabled: Boolean(resolvedProjectKey),
  });

  // Fetch issue custom field values (both editable and cached scripted)
  const { data: results = [] } = useQuery({
    queryKey: qk.customFields.issue(issueKey),
    queryFn: () => fetchIssueCustomFields(issueKey),
    enabled: Boolean(issueKey && definitions.length > 0),
  });

  // Map results by field_id and slug for fast lookup
  const resultsByFieldId = useMemo(() => {
    const map = new Map<string, CustomFieldExecutionResult>();
    for (const r of results) {
      map.set(r.field_id, r);
    }
    return map;
  }, [results]);

  const editableDefs = useMemo(() => {
    if (mode === 'scripted') return [];
    return definitions
      .filter((d) => d.field_kind === 'editable' && d.is_enabled)
      .slice()
      .sort((a, b) => (a.sort_order ?? 0) - (b.sort_order ?? 0));
  }, [definitions, mode]);

  const scriptedDefs = useMemo(() => {
    if (mode === 'editable') return [];
    return definitions.filter((d) => d.field_kind !== 'editable' && d.is_enabled);
  }, [definitions, mode]);

  // Execute mutation for scripted fields
  const executeMutation = useMutation({
    mutationFn: async (fieldId: string) => {
      return executeCustomField(issueKey, fieldId);
    },
    onSuccess: (updatedResult, fieldId) => {
      queryClient.setQueryData<CustomFieldExecutionResult[]>(
        qk.customFields.issue(issueKey),
        (old = []) => {
          const index = old.findIndex((r) => r.field_id === fieldId);
          if (index >= 0) {
            const next = [...old];
            next[index] = updatedResult;
            return next;
          }
          return [...old, updatedResult];
        },
      );
    },
    onSettled: (_data, _error, fieldId) => {
      inFlightRef.current.delete(fieldId);
      setInFlightFieldIds(new Set(inFlightRef.current));
    },
  });

  // Persist mutation for editable fields
  const putMutation = useMutation({
    mutationFn: async ({
      def,
      nextValue,
    }: {
      def: CustomFieldDefinition;
      nextValue: unknown;
    }) => {
      return putIssueCustomFieldValue(issueKey, def.slug, nextValue);
    },
    onSuccess: (updatedResult, { def }) => {
      queryClient.setQueryData<CustomFieldExecutionResult[]>(
        qk.customFields.issue(issueKey),
        (old = []) => {
          const index = old.findIndex((r) => r.field_id === def.id);
          if (index >= 0) {
            const next = [...old];
            next[index] = updatedResult;
            return next;
          }
          return [...old, updatedResult];
        },
      );
      setFieldErrors((prev) => (prev[def.id] ? { ...prev, [def.id]: undefined } : prev));
      setEditingFieldId((curr) => (curr === def.id ? null : curr));
      onEditableValueChange?.(def.slug, updatedResult.value);
    },
    onError: (err: Error, { def }) => {
      setFieldErrors((prev) => ({
        ...prev,
        [def.id]: err.message,
      }));
    },
  });

  // In-flight deduplication handler for scripted refresh click
  const handleRefresh = useCallback(
    (fieldId: string) => {
      if (inFlightRef.current.has(fieldId)) {
        return; // Deduplicate in-flight click
      }
      inFlightRef.current.add(fieldId);
      setInFlightFieldIds(new Set(inFlightRef.current));
      executeMutation.mutate(fieldId);
    },
    [executeMutation],
  );

  const resolveEditableValue = (def: CustomFieldDefinition): unknown => {
    const res = resultsByFieldId.get(def.id);
    if (res !== undefined) {
      return res.value;
    }
    if (
      initialValues &&
      Object.prototype.hasOwnProperty.call(initialValues, def.slug)
    ) {
      return initialValues[def.slug];
    }
    return def.default_value ?? null;
  };

  const startInlineEdit = (def: CustomFieldDefinition, currentStr: string) => {
    setEditingFieldId(def.id);
    setDraftText(currentStr);
    setFieldErrors((prev) => (prev[def.id] ? { ...prev, [def.id]: undefined } : prev));
  };

  const cancelInlineEdit = (fieldId: string) => {
    setEditingFieldId((curr) => (curr === fieldId ? null : curr));
  };

  const commitInlineEdit = (def: CustomFieldDefinition) => {
    const trimmed = draftText.trim();
    if (def.output_format === 'number') {
      if (trimmed === '') {
        putMutation.mutate({ def, nextValue: null });
        return;
      }
      const parsed = Number(trimmed);
      if (!Number.isFinite(parsed)) {
        setFieldErrors((prev) => ({ ...prev, [def.id]: 'Enter a finite number.' }));
        return;
      }
      putMutation.mutate({ def, nextValue: parsed });
      return;
    }
    putMutation.mutate({ def, nextValue: trimmed === '' ? null : trimmed });
  };

  const renderEditableControl = (def: CustomFieldDefinition): JSX.Element => {
    const currentVal = resolveEditableValue(def);
    const meta = def.output_format_metadata;
    const isEditing = canEdit && editingFieldId === def.id;

    switch (def.output_format) {
      case 'url': {
        const rawUrl = typeof currentVal === 'string' ? currentVal.trim() : '';
        const placeholder =
          typeof meta.placeholder === 'string' && meta.placeholder.trim()
            ? meta.placeholder
            : 'https://...';

        if (isEditing) {
          return (
            <div className="custom-field-inline-editor">
              <input
                type="url"
                className="prop-row__input custom-field-inline-input"
                aria-label={def.name}
                placeholder={placeholder}
                value={draftText}
                onChange={(e) => {
                  setDraftText(e.target.value);
                }}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') {
                    e.preventDefault();
                    commitInlineEdit(def);
                  } else if (e.key === 'Escape') {
                    e.preventDefault();
                    cancelInlineEdit(def.id);
                  }
                }}
                data-testid={`editable-input-${def.slug}`}
              />
              <button
                type="button"
                className="custom-field-inline-action custom-field-inline-action--save"
                onClick={() => {
                  commitInlineEdit(def);
                }}
                disabled={putMutation.isPending}
                data-testid={`save-editable-${def.slug}`}
              >
                Save
              </button>
              <button
                type="button"
                className="custom-field-inline-action"
                onClick={() => {
                  cancelInlineEdit(def.id);
                }}
                data-testid={`cancel-editable-${def.slug}`}
              >
                Cancel
              </button>
            </div>
          );
        }

        return (
          <div className="custom-field-url-row">
            {rawUrl && isSafeHttpUrl(rawUrl) ? (
              <a
                href={rawUrl}
                target="_blank"
                rel="noopener noreferrer nofollow"
                className="custom-field-url-link custom-field-editable-url-link"
                title={rawUrl}
                data-testid={`custom-field-value-${def.slug}`}
              >
                {rawUrl}
              </a>
            ) : rawUrl ? (
              <span
                className="custom-field-url-text"
                data-testid={`custom-field-value-${def.slug}`}
              >
                {rawUrl}
              </span>
            ) : (
              <span
                className="custom-field-empty-placeholder"
                data-testid={`custom-field-empty-${def.slug}`}
              >
                Not set
              </span>
            )}
            {canEdit && (
              <button
                type="button"
                className="custom-field-inline-edit-btn"
                aria-label={`Edit ${def.name}`}
                onClick={() => {
                  startInlineEdit(def, rawUrl);
                }}
                data-testid={`edit-field-btn-${def.slug}`}
              >
                {rawUrl ? 'Edit' : 'Set URL'}
              </button>
            )}
          </div>
        );
      }

      case 'select': {
        const options = Array.isArray(meta.options)
          ? (meta.options as SelectOptionConfig[])
          : [];
        const selectedStr = typeof currentVal === 'string' ? currentVal : '';

        if (!canEdit) {
          return selectedStr ? (
            <CustomFieldValue
              format="select"
              value={selectedStr}
              metadata={meta}
              testId={`custom-field-value-${def.slug}`}
            />
          ) : (
            <span
              className="custom-field-empty-placeholder"
              data-testid={`custom-field-empty-${def.slug}`}
            >
              Not set
            </span>
          );
        }

        return (
          <div className="custom-field-select-wrap">
            <select
              className="prop-row__select"
              aria-label={def.name}
              value={selectedStr}
              onChange={(e) => {
                const next = e.target.value === '' ? null : e.target.value;
                putMutation.mutate({ def, nextValue: next });
              }}
              data-testid={`editable-select-${def.slug}`}
            >
              {(!def.is_required || !selectedStr) && <option value="">Unset</option>}
              {options.map((opt) => (
                <option key={opt.value} value={opt.value}>
                  {opt.label?.trim() ? opt.label : opt.value}
                </option>
              ))}
            </select>
            {selectedStr && (
              <CustomFieldValue
                format="select"
                value={selectedStr}
                metadata={meta}
                testId={`custom-field-value-${def.slug}`}
              />
            )}
          </div>
        );
      }

      case 'multi_select': {
        const options = Array.isArray(meta.options)
          ? (meta.options as SelectOptionConfig[])
          : [];
        const selectedValues = Array.isArray(currentVal)
          ? currentVal.filter((v): v is string => typeof v === 'string')
          : [];

        if (!canEdit) {
          return selectedValues.length > 0 ? (
            <CustomFieldValue
              format="multi_select"
              value={selectedValues}
              metadata={meta}
              testId={`custom-field-value-${def.slug}`}
            />
          ) : (
            <span
              className="custom-field-empty-placeholder"
              data-testid={`custom-field-empty-${def.slug}`}
            >
              Not set
            </span>
          );
        }

        const remainingOptions = options.filter((opt) => !selectedValues.includes(opt.value));

        return (
          <div className="custom-field-multi-wrap" data-testid={`custom-field-value-${def.slug}`}>
            {selectedValues.map((val) => {
              const matched = options.find((o) => o.value === val);
              const label = matched?.label?.trim() ? matched.label : val;
              const colorToken = matched?.color_token ?? 'neutral';
              return (
                <span
                  key={val}
                  className={`custom-field-badge custom-field-badge--${colorToken} custom-field-multi-chip`}
                >
                  <span>{label}</span>
                  <button
                    type="button"
                    className="custom-field-multi-chip-remove"
                    aria-label={`Remove ${label} from ${def.name}`}
                    onClick={() => {
                      const next = selectedValues.filter((v) => v !== val);
                      putMutation.mutate({ def, nextValue: next });
                    }}
                    data-testid={`remove-multi-${def.slug}-${val}`}
                  >
                    ×
                  </button>
                </span>
              );
            })}
            {remainingOptions.length > 0 && (
              <select
                className="prop-row__select custom-field-multi-adder"
                aria-label={`Add ${def.name}`}
                value=""
                onChange={(e) => {
                  const chosen = e.target.value;
                  if (chosen && !selectedValues.includes(chosen)) {
                    putMutation.mutate({ def, nextValue: [...selectedValues, chosen] });
                  }
                }}
                data-testid={`editable-multi-select-${def.slug}`}
              >
                <option value="">+ Add...</option>
                {remainingOptions.map((opt) => (
                  <option key={opt.value} value={opt.value}>
                    {opt.label?.trim() ? opt.label : opt.value}
                  </option>
                ))}
              </select>
            )}
          </div>
        );
      }

      case 'number': {
        const hasNumber = typeof currentVal === 'number' && Number.isFinite(currentVal);
        if (!canEdit) {
          return hasNumber ? (
            <CustomFieldValue
              format="number"
              value={currentVal}
              metadata={meta}
              testId={`custom-field-value-${def.slug}`}
            />
          ) : (
            <span
              className="custom-field-empty-placeholder"
              data-testid={`custom-field-empty-${def.slug}`}
            >
              Not set
            </span>
          );
        }

        if (isEditing) {
          return (
            <div className="custom-field-inline-editor">
              <input
                type="number"
                step="any"
                className="prop-row__input custom-field-inline-input"
                aria-label={def.name}
                value={draftText}
                onChange={(e) => {
                  setDraftText(e.target.value);
                }}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') {
                    e.preventDefault();
                    commitInlineEdit(def);
                  } else if (e.key === 'Escape') {
                    e.preventDefault();
                    cancelInlineEdit(def.id);
                  }
                }}
                data-testid={`editable-input-${def.slug}`}
              />
              <button
                type="button"
                className="custom-field-inline-action custom-field-inline-action--save"
                onClick={() => {
                  commitInlineEdit(def);
                }}
                disabled={putMutation.isPending}
                data-testid={`save-editable-${def.slug}`}
              >
                Save
              </button>
              <button
                type="button"
                className="custom-field-inline-action"
                onClick={() => {
                  cancelInlineEdit(def.id);
                }}
                data-testid={`cancel-editable-${def.slug}`}
              >
                Cancel
              </button>
            </div>
          );
        }

        return (
          <button
            type="button"
            className={`custom-field-click-to-edit ${!hasNumber ? 'custom-field-click-to-edit--empty' : ''}`}
            aria-label={`Edit ${def.name}`}
            onClick={() => {
              startInlineEdit(def, hasNumber ? String(currentVal) : '');
            }}
            data-testid={`custom-field-value-${def.slug}`}
          >
            {hasNumber ? (
              <CustomFieldValue format="number" value={currentVal} metadata={meta} />
            ) : (
              'Click to set...'
            )}
          </button>
        );
      }

      case 'date': {
        const rawDate = typeof currentVal === 'string' ? currentVal : '';
        if (!canEdit) {
          return rawDate ? (
            <CustomFieldValue
              format="date"
              value={rawDate}
              metadata={meta}
              testId={`custom-field-value-${def.slug}`}
            />
          ) : (
            <span
              className="custom-field-empty-placeholder"
              data-testid={`custom-field-empty-${def.slug}`}
            >
              Not set
            </span>
          );
        }

        return (
          <input
            type="date"
            className="prop-row__input custom-field-date-input"
            aria-label={def.name}
            value={rawDate}
            onChange={(e) => {
              putMutation.mutate({ def, nextValue: e.target.value || null });
            }}
            data-testid={`editable-date-${def.slug}`}
          />
        );
      }

      case 'boolean': {
        const trueLabel =
          typeof meta.true_label === 'string' && meta.true_label.trim()
            ? meta.true_label
            : 'Yes';
        const falseLabel =
          typeof meta.false_label === 'string' && meta.false_label.trim()
            ? meta.false_label
            : 'No';

        if (!canEdit) {
          return typeof currentVal === 'boolean' ? (
            <CustomFieldValue
              format="boolean"
              value={currentVal}
              metadata={meta}
              testId={`custom-field-value-${def.slug}`}
            />
          ) : (
            <span
              className="custom-field-empty-placeholder"
              data-testid={`custom-field-empty-${def.slug}`}
            >
              Not set
            </span>
          );
        }

        const isChecked = currentVal === true;
        return (
          <label className="custom-field-bool-toggle">
            <input
              type="checkbox"
              aria-label={def.name}
              checked={isChecked}
              onChange={(e) => {
                putMutation.mutate({ def, nextValue: e.target.checked });
              }}
              data-testid={`editable-checkbox-${def.slug}`}
            />
            <span data-testid={`custom-field-value-${def.slug}`}>
              {isChecked ? trueLabel : falseLabel}
            </span>
          </label>
        );
      }

      default: {
        // Default: 'text'
        const rawText = typeof currentVal === 'string' ? currentVal : '';
        const isMonospace = Boolean(meta.monospace);
        const prefix = typeof meta.prefix === 'string' ? meta.prefix : '';
        const placeholder =
          typeof meta.placeholder === 'string' && meta.placeholder.trim()
            ? meta.placeholder
            : 'Click to set...';

        if (!canEdit) {
          return rawText ? (
            <CustomFieldValue
              format="text"
              value={rawText}
              metadata={meta}
              testId={`custom-field-value-${def.slug}`}
            />
          ) : (
            <span
              className="custom-field-empty-placeholder"
              data-testid={`custom-field-empty-${def.slug}`}
            >
              Not set
            </span>
          );
        }

        if (isEditing) {
          return (
            <div className="custom-field-inline-editor">
              <input
                type="text"
                className={`prop-row__input custom-field-inline-input ${isMonospace ? 'mono' : ''}`}
                aria-label={def.name}
                placeholder={placeholder}
                value={draftText}
                onChange={(e) => {
                  setDraftText(e.target.value);
                }}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') {
                    e.preventDefault();
                    commitInlineEdit(def);
                  } else if (e.key === 'Escape') {
                    e.preventDefault();
                    cancelInlineEdit(def.id);
                  }
                }}
                data-testid={`editable-input-${def.slug}`}
              />
              <button
                type="button"
                className="custom-field-inline-action custom-field-inline-action--save"
                onClick={() => {
                  commitInlineEdit(def);
                }}
                disabled={putMutation.isPending}
                data-testid={`save-editable-${def.slug}`}
              >
                Save
              </button>
              <button
                type="button"
                className="custom-field-inline-action"
                onClick={() => {
                  cancelInlineEdit(def.id);
                }}
                data-testid={`cancel-editable-${def.slug}`}
              >
                Cancel
              </button>
            </div>
          );
        }

        return (
          <button
            type="button"
            className={`custom-field-click-to-edit ${isMonospace ? 'custom-field-mono' : ''} ${!rawText ? 'custom-field-click-to-edit--empty' : ''}`}
            aria-label={`Edit ${def.name}`}
            onClick={() => {
              startInlineEdit(def, rawText);
            }}
            data-testid={`custom-field-value-${def.slug}`}
          >
            {rawText ? `${prefix}${rawText}` : placeholder}
          </button>
        );
      }
    }
  };

  // If project has 0 matching custom fields for this mode, do not mount section in DOM (S7.1)
  if (editableDefs.length === 0 && scriptedDefs.length === 0) {
    return null;
  }

  return (
    <>
      {editableDefs.length > 0 && (
        <section
          className="custom-fields-editable-section"
          aria-label="Custom Fields"
          data-testid="editable-custom-fields-section"
        >
          {editableDefs.map((def) => {
            const fieldErr = fieldErrors[def.id];
            return (
              <div
                key={def.id}
                className="prop-row prop-row--custom-field"
                data-prop={`custom-field-${def.slug}`}
                data-testid={`custom-field-row-${def.slug}`}
              >
                <div className="prop-row__label" title={def.name}>
                  <span className="custom-fields-rail-label-text">{def.name}</span>
                  <FieldHelpHint
                    title={def.name}
                    summary={`Editable Custom Field (${def.slug}) of type ${def.output_format}.`}
                    validValues={[
                      { label: 'Mode', description: 'Editable Value' },
                      { label: 'Type', description: def.output_format },
                      { label: 'Required', description: def.is_required ? 'Yes' : 'No' },
                    ]}
                    docHref="/docs/guide-custom-fields#editable-types"
                    testId={`rail-field-hint-${def.slug}`}
                  />
                </div>
                <div className="prop-row__value custom-field-editable-cell">
                  {renderEditableControl(def)}
                </div>
                {fieldErr && (
                  <div
                    className="prop-row__alert"
                    role="alert"
                    data-testid={`editable-field-error-${def.slug}`}
                  >
                    {fieldErr}
                  </div>
                )}
              </div>
            );
          })}
        </section>
      )}

      {scriptedDefs.length > 0 && (
        <section
          className="custom-fields-rail-section"
          aria-label="Custom Fields (Admin-Defined 🧪)"
          data-testid="custom-fields-rail-section"
        >
          <h3 className="custom-fields-rail-header custom-fields-rail-title">
            Custom Fields (Admin-Defined 🧪)
          </h3>
          <div className="custom-fields-rail-rows">
            {scriptedDefs.map((def: CustomFieldDefinition) => {
              const result = resultsByFieldId.get(def.id);
              const isInFlight = inFlightFieldIds.has(def.id);

              const defTier = def.tier;
              const tier: string | null | undefined =
                result?.tier ??
                (defTier === 'wasm' ? 'Wasmtime' : defTier === 'nsjail' ? 'nsjail' : defTier);
              const tokenScope = result?.token_scope ?? def.target_scope ?? 'PROJECT';
              const credentialMode =
                result?.credential_mode ?? def.credential_mode ?? 'INVOKING_USER';
              const latencyMs = result?.last_latency_ms;

              const hasError = result?.status === 'ERROR';
              const errorMessage = hasError ? mapServerErrorCode(result.error_code) : null;

              return (
                <div
                  key={def.id}
                  className="custom-fields-rail-row"
                  data-testid={`custom-field-row-${def.slug}`}
                >
                  <div className="custom-fields-rail-label" title={def.name}>
                    <span className="custom-fields-rail-label-text">{def.name}</span>
                    <FieldHelpHint
                      title={def.name}
                      summary={`Custom Field (${def.slug}) with ${def.output_format} output format.`}
                      validValues={[
                        {
                          label: 'Flavor',
                          description:
                            def.tier === 'nsjail'
                              ? 'nsjail container'
                              : def.script_source?.startsWith('scalar:')
                                ? 'Scalar'
                                : def.script_source?.startsWith('formula:')
                                  ? 'Formula'
                                  : 'WebAssembly',
                        },
                        { label: 'Tier', description: def.tier ?? 'wasm' },
                        { label: 'Scope', description: def.target_scope ?? 'PROJECT' },
                        { label: 'Mode', description: def.credential_mode ?? 'INVOKING_USER' },
                      ]}
                      docHref={resolveScriptedFieldDocHref(def.output_format)}
                      testId={`rail-field-hint-${def.slug}`}
                    />
                  </div>

                  <div className="custom-fields-rail-pill">
                    <EmojiHint
                      kind="scriptedField"
                      testId={`custom-field-emoji-hint-${def.slug}`}
                      content={
                        <div
                          className="custom-field-hint-content"
                          data-testid={`custom-field-hint-popover-${def.slug}`}
                        >
                          {tier !== null && tier !== undefined && (
                            <>
                              <div className="custom-field-hint-line">
                                <strong>Tier:</strong> {tier}
                              </div>
                              <div className="custom-field-hint-line">
                                <strong>Scope:</strong> {tokenScope}
                              </div>
                              <div className="custom-field-hint-line">
                                <strong>Principal:</strong> {credentialMode}
                              </div>
                            </>
                          )}
                          <div className="custom-field-hint-line">
                            <strong>Latency:</strong>{' '}
                            {latencyMs !== undefined ? `${String(latencyMs)}ms` : 'N/A'}
                          </div>
                        </div>
                      }
                    />

                    <div className="custom-fields-rail-value">
                      {result?.error_code === 'SANDBOX_UNAVAILABLE_IN_STANDALONE' ? (
                        <span className="custom-field-sandbox-error-wrap">
                          <EmojiHint
                            kind="scriptedField"
                            testId={`custom-field-sandbox-hint-${def.slug}`}
                            content="Optional CLI Sandbox not enabled in single-container mode (nsjail/advanced CLI requires multi-container deployment)."
                          />
                          <span
                            className="custom-field-error-inline custom-field-error--sandbox"
                            data-testid={`custom-field-error-${def.slug}`}
                          >
                            {errorMessage}
                          </span>
                        </span>
                      ) : hasError ? (
                        <span
                          className="custom-field-error-inline"
                          data-testid={`custom-field-error-${def.slug}`}
                        >
                          {errorMessage}
                        </span>
                      ) : result ? (
                        <CustomFieldValue
                          format={def.output_format}
                          value={result.value}
                          metadata={def.output_format_metadata}
                          testId={`custom-field-value-${def.slug}`}
                        />
                      ) : (
                        <span
                          className="custom-field-uncomputed"
                          data-testid={`custom-field-uncomputed-${def.slug}`}
                        >
                          Uncomputed
                        </span>
                      )}
                    </div>

                    {canEdit && (
                      <button
                        type="button"
                        className="custom-fields-refresh-btn"
                        aria-label={`Refresh ${def.name}`}
                        aria-busy={isInFlight ? 'true' : 'false'}
                        disabled={isInFlight}
                        onClick={() => {
                          handleRefresh(def.id);
                        }}
                        data-testid={`refresh-field-${def.slug}`}
                      >
                        ↻
                      </button>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        </section>
      )}
    </>
  );
}

/**
 * Properties-rail section wrapper. Safe when mounted without QueryClientProvider.
 */
export function CustomFieldsRailSection(
  props: CustomFieldsRailSectionProps,
): JSX.Element | null {
  const client = React.useContext(QueryClientContext);
  if (!client) {
    return null;
  }
  return <CustomFieldsRailSectionInner {...props} />;
}
