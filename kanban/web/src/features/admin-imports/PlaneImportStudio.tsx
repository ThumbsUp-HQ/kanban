// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import React, { useState, useRef, type JSX } from 'react';
import { Link } from 'react-router';
import {
  submitPlaneImport,
  submitImport,
  downloadPortableExport,
  type ImportDiffReport,
  type ImportSource,
} from './planeImportApi';
import { EmojiHint } from '../../components/emoji/EmojiHint';
import { StudioDocLink } from '../../components/help/StudioDocLink';
import { FieldHelpHint } from '../../components/help/FieldHelpHint';
import { AdminStudioSubnav } from '../admin/AdminStudioSubnav';
import { AdvancedSection } from '../../ui/AdvancedSection';
import { isAal2StepUpCancelled } from '../../api/client';
import './PlaneImportStudio.css';

export interface EntityCounts {
  projects: number;
  states: number;
  issues: number;
  cycles: number;
  modules: number;
  comments: number;
  members: number;
}

export function extractEntityCounts(bundle: unknown): EntityCounts | null {
  if (!bundle) return null;
  if (typeof bundle === 'string') {
    const lines = bundle.trim().split(/\r?\n/).filter((l) => l.trim().length > 0);
    const count = Math.max(0, lines.length - 1);
    return {
      projects: 0,
      states: 0,
      issues: count,
      cycles: 0,
      modules: 0,
      comments: 0,
      members: 0,
    };
  }
  if (Array.isArray(bundle)) {
    return {
      projects: 0,
      states: 0,
      issues: bundle.length,
      cycles: 0,
      modules: 0,
      comments: 0,
      members: 0,
    };
  }
  if (typeof bundle === 'object') {
    const b = bundle as Record<string, unknown>;
    return {
      projects: Array.isArray(b.projects) ? b.projects.length : 0,
      states: Array.isArray(b.states) ? b.states.length : 0,
      issues: Array.isArray(b.issues) ? b.issues.length : 0,
      cycles: Array.isArray(b.cycles) ? b.cycles.length : 0,
      modules: Array.isArray(b.modules) ? b.modules.length : 0,
      comments: Array.isArray(b.issue_comments)
        ? b.issue_comments.length
        : Array.isArray(b.comments)
          ? b.comments.length
          : 0,
      members: Array.isArray(b.members)
        ? b.members.length
        : Array.isArray(b.users)
          ? b.users.length
          : 0,
    };
  }
  return null;
}

export function PlaneImportStudio(): JSX.Element {
  const [source, setSource] = useState<ImportSource>('plane');
  const [projectKey, setProjectKey] = useState<string>('');
  const [inputMode, setInputMode] = useState<'upload' | 'paste'>('upload');
  const [rawJson, setRawJson] = useState<string>('');
  const [bundleData, setBundleData] = useState<unknown>(null);
  const [fileName, setFileName] = useState<string | null>(null);
  const [workspaceSlug, setWorkspaceSlug] = useState<string>('');

  // Advanced Import Options
  const [userMappingJson, setUserMappingJson] = useState<string>('');
  const [userMappingError, setUserMappingError] = useState<string | null>(null);

  const parseUserMap = (raw: string): Record<string, string> | undefined => {
    const trimmed = raw.trim();
    if (!trimmed) {
      setUserMappingError(null);
      return undefined;
    }
    try {
      const parsed = JSON.parse(trimmed) as unknown;
      if (typeof parsed !== 'object' || parsed === null || Array.isArray(parsed)) {
        throw new Error('User mapping must be a JSON object mapping source identifiers to local usernames or emails.');
      }
      const result: Record<string, string> = {};
      for (const [k, v] of Object.entries(parsed)) {
        result[k] = String(v);
      }
      setUserMappingError(null);
      return result;
    } catch (err) {
      const msg =
        err instanceof Error && err.message.includes('User mapping must be')
          ? err.message
          : 'Invalid User Mapping JSON: please provide a valid JSON object of key-value string pairs.';
      setUserMappingError(msg);
      throw new Error(msg);
    }
  };

  const [stage, setStage] = useState<'input' | 'preview' | 'executing' | 'done'>('input');
  const [diffReport, setDiffReport] = useState<ImportDiffReport | null>(null);
  const [loading, setLoading] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);
  const [isDragOver, setIsDragOver] = useState<boolean>(false);

  // Portable Export panel states
  const [exportWorkspaceSlug, setExportWorkspaceSlug] = useState<string>('');
  const [exportScrub, setExportScrub] = useState<boolean>(false);
  const [exportLoading, setExportLoading] = useState<boolean>(false);
  const [exportError, setExportError] = useState<string | null>(null);
  const [exportSuccess, setExportSuccess] = useState<string | null>(null);

  const fileInputRef = useRef<HTMLInputElement>(null);

  const getSourceName = (s: ImportSource): string => {
    switch (s) {
      case 'plane':
        return 'Plane';
      case 'jira':
        return 'Jira';
      case 'github':
        return 'GitHub';
      case 'linear':
        return 'Linear';
    }
  };

  const parseAndSetBundle = (contentStr: string, name?: string): boolean => {
    setError(null);
    try {
      let parsed: unknown;
      try {
        parsed = JSON.parse(contentStr);
      } catch (jsonErr) {
        if (source === 'linear' && (contentStr.includes(',') || contentStr.includes('\n'))) {
          parsed = contentStr;
        } else {
          throw jsonErr;
        }
      }

      if (source === 'plane') {
        if (typeof parsed !== 'object' || parsed === null || Array.isArray(parsed)) {
          throw new Error('Plane export bundle must be a JSON object with entity arrays.');
        }
      }
      setBundleData(parsed);
      if (name) {
        setFileName(name);
      }
      return true;
    } catch (err: unknown) {
      /* v8 ignore next 7 */
      if (err instanceof Error) {
        setError(`Invalid ${source === 'linear' ? 'JSON or CSV' : 'JSON'}: ${err.message}`);
      } else {
        setError(
          `Failed to parse ${source === 'linear' ? 'JSON or CSV' : 'JSON'} export bundle.`,
        );
      }
      setBundleData(null);
      return false;
    }
  };

  const handleFileChange = (e: React.ChangeEvent<HTMLInputElement>): void => {
    const file = e.target.files?.[0];
    /* v8 ignore next */
    if (!file) return;

    const reader = new FileReader();
    reader.onload = (event) => {
      const content = event.target?.result as string;
      parseAndSetBundle(content, file.name);
    };
    /* v8 ignore next 3 */
    reader.onerror = () => {
      setError('Failed to read uploaded file.');
    };
    reader.readAsText(file);
  };

  const handleDrop = (e: React.DragEvent<HTMLDivElement>): void => {
    e.preventDefault();
    setIsDragOver(false);
    const file = e.dataTransfer.files[0];
    /* v8 ignore next */
    if (!file) return;

    const reader = new FileReader();
    reader.onload = (event) => {
      const content = event.target?.result as string;
      parseAndSetBundle(content, file.name);
    };
    /* v8 ignore next 3 */
    reader.onerror = () => {
      setError('Failed to read dropped file.');
    };
    reader.readAsText(file);
  };

  const handlePasteChange = (e: React.ChangeEvent<HTMLTextAreaElement>): void => {
    const val = e.target.value;
    setRawJson(val);
    /* v8 ignore next 5 */
    if (!val.trim()) {
      setBundleData(null);
      setError(null);
      return;
    }
    parseAndSetBundle(val);
  };

  const handleRunDryRun = async (): Promise<void> => {
    const sourceName = getSourceName(source);
    /* v8 ignore next 6 */
    if (!bundleData) {
      setError(
        `Please upload or paste a valid ${sourceName} ${source === 'linear' ? 'JSON or CSV' : 'JSON'} export bundle.`,
      );
      return;
    }
    let userMap: Record<string, string> | undefined;
    try {
      userMap = parseUserMap(userMappingJson);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Invalid User Mapping JSON');
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const payload = {
        bundle_data: bundleData,
        project_key: projectKey.trim() || undefined,
        dry_run: true,
        user_map: userMap,
        workspace_slug: workspaceSlug.trim() || undefined,
      };
      const report =
        source === 'plane'
          ? await submitPlaneImport(payload)
          : await submitImport(source, payload);
      setDiffReport(report);
      setStage('preview');
    } catch (err: unknown) {
      /* v8 ignore start */
      if (isAal2StepUpCancelled(err)) {
        return;
      }
      /* v8 ignore stop */
      /* v8 ignore next 5 */
      if (err instanceof Error) {
        setError(err.message);
      } else {
        setError(`Failed to execute ${sourceName} dry-run simulation.`);
      }
    } finally {
      setLoading(false);
    }
  };

  const handleExecuteImport = async (): Promise<void> => {
    /* v8 ignore next */
    if (!bundleData) return;
    const sourceName = getSourceName(source);
    let userMap: Record<string, string> | undefined;
    try {
      userMap = parseUserMap(userMappingJson);
    /* v8 ignore start - defensive fallback if mapping mutated while in preview */
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Invalid User Mapping JSON');
      setStage('preview');
      return;
    }
    /* v8 ignore stop */
    setLoading(true);
    setStage('executing');
    setError(null);
    try {
      const payload = {
        bundle_data: bundleData,
        project_key: projectKey.trim() || undefined,
        dry_run: false,
        user_map: userMap,
        workspace_slug: workspaceSlug.trim() || undefined,
      };
      const report =
        source === 'plane'
          ? await submitPlaneImport(payload)
          : await submitImport(source, payload);
      setDiffReport(report);
      setStage('done');
    } catch (err: unknown) {
      /* v8 ignore start */
      if (isAal2StepUpCancelled(err)) {
        return;
      }
      /* v8 ignore stop */
      /* v8 ignore next 5 */
      if (err instanceof Error) {
        setError(err.message);
      } else {
        setError(`${sourceName} live import execution failed.`);
      }
      setStage('preview');
    } finally {
      setLoading(false);
    }
  };

  const handleTriggerExport = async (): Promise<void> => {
    setExportLoading(true);
    setExportError(null);
    setExportSuccess(null);
    try {
      const blob = await downloadPortableExport({
        workspace_slug: exportWorkspaceSlug.trim() || undefined,
        scrub_text: exportScrub,
      });
      const url = window.URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      const targetSlug = exportWorkspaceSlug.trim() || 'workspace';
      a.download = `kanban-${targetSlug}-portable.tar.gz`;
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      window.URL.revokeObjectURL(url);
      setExportSuccess(`Successfully downloaded kanban-${targetSlug}-portable.tar.gz`);
    } catch (err: unknown) {
      /* v8 ignore start */
      if (isAal2StepUpCancelled(err)) {
        return;
      }
      /* v8 ignore stop */
      /* v8 ignore next 5 */
      if (err instanceof Error) {
        setExportError(err.message);
      } else {
        setExportError('Failed to generate and download portable workspace export.');
      }
    } finally {
      setExportLoading(false);
    }
  };

  const handleReset = (): void => {
    setStage('input');
    setDiffReport(null);
    setError(null);
  };

  const entityCounts = extractEntityCounts(bundleData);
  const sourceName = getSourceName(source);

  return (
    <div className="kb-plane-import-container" data-testid="plane-import-studio">
      <header className="kb-plane-import-header">
        <div>
          <h1 className="kb-plane-import-title" data-testid="studio-title">
            Migration Import Studio
          </h1>
          <p className="kb-plane-import-subtitle">
            Upload or paste {source === 'plane' ? 'Plane' : sourceName} export bundles, inspect
            entity counts, simulate state mappings and idempotency diffs in dry-run, and execute live
            workspace migrations.
          </p>
        </div>
        <div className="kb-plane-import-header-actions">
          <StudioDocLink
            href="/docs/multi-source-migration-and-key-alias-redirects#overview-and-lossless-migration-philosophy"
            title="Migration and Key Alias Redirects Runbook"
            testId="plane-import-doc-link"
          />
        </div>
      </header>

      <AdminStudioSubnav activeTab="imports" />

      <div
        className="kb-plane-mode-row kb-plane-source-row"
        data-testid="source-selector-bar"
        role="group"
        aria-label="Import source"
      >
        <button
          type="button"
          className={`kb-plane-mode-btn ${source === 'plane' ? 'kb-plane-mode-active' : ''}`}
          data-testid="source-plane-btn"
          aria-pressed={source === 'plane'}
          onClick={() => {
            setSource('plane');
            setBundleData(null);
            setError(null);
          }}
        >
          Plane
        </button>
        <button
          type="button"
          className={`kb-plane-mode-btn ${source === 'jira' ? 'kb-plane-mode-active' : ''}`}
          data-testid="source-jira-btn"
          aria-pressed={source === 'jira'}
          onClick={() => {
            setSource('jira');
            setBundleData(null);
            setError(null);
          }}
        >
          Jira
        </button>
        <button
          type="button"
          className={`kb-plane-mode-btn ${source === 'github' ? 'kb-plane-mode-active' : ''}`}
          data-testid="source-github-btn"
          aria-pressed={source === 'github'}
          onClick={() => {
            setSource('github');
            setBundleData(null);
            setError(null);
          }}
        >
          GitHub Issues
        </button>
        <button
          type="button"
          className={`kb-plane-mode-btn ${source === 'linear' ? 'kb-plane-mode-active' : ''}`}
          data-testid="source-linear-btn"
          aria-pressed={source === 'linear'}
          onClick={() => {
            setSource('linear');
            setBundleData(null);
            setError(null);
          }}
        >
          Linear
        </button>
      </div>

      {error !== null && (
        <div
          className="kb-plane-alert kb-plane-alert-error"
          role="alert"
          data-testid="error-alert"
        >
          {error}
        </div>
      )}

      {/* Stage 0: Input Bundle Selection */}
      {stage === 'input' && (
        <section className="kb-plane-section" data-testid="import-input-section">
          <h2 className="kb-plane-section-title">
            <EmojiHint kind="rawMarkdown" /> Step 1: Select {sourceName} Export Bundle
          </h2>

          <div className="kb-plane-mode-row" role="group" aria-label="Input mode">
            <button
              type="button"
              className={`kb-plane-mode-btn ${inputMode === 'upload' ? 'kb-plane-mode-active' : ''}`}
              data-testid="mode-upload-btn"
              aria-pressed={inputMode === 'upload'}
              onClick={() => {
                setInputMode('upload');
              }}
            >
              Upload Export {source === 'linear' ? 'JSON/CSV' : 'JSON'} File
            </button>
            <button
              type="button"
              className={`kb-plane-mode-btn ${inputMode === 'paste' ? 'kb-plane-mode-active' : ''}`}
              data-testid="mode-paste-btn"
              aria-pressed={inputMode === 'paste'}
              onClick={() => {
                setInputMode('paste');
              }}
            >
              Paste Raw {source === 'linear' ? 'JSON/CSV' : 'JSON'}
            </button>
          </div>

          {inputMode === 'upload' ? (
            <div
              className={`kb-plane-dropzone ${isDragOver ? 'kb-plane-dropzone-active' : ''}`}
              role="button"
              tabIndex={0}
              aria-label={`Choose ${sourceName} export file`}
              data-testid="dropzone-area"
              onDragOver={(e) => {
                e.preventDefault();
                setIsDragOver(true);
              }}
              onDragLeave={() => {
                setIsDragOver(false);
              }}
              onDrop={handleDrop}
              onClick={(e) => {
                if (e.target !== fileInputRef.current) {
                  fileInputRef.current?.click();
                }
              }}
              onKeyDown={(e) => {
                if (e.key === 'Enter' || e.key === ' ') {
                  e.preventDefault();
                  fileInputRef.current?.click();
                }
              }}
            >
              <input
                ref={fileInputRef}
                type="file"
                accept={
                  source === 'linear'
                    ? '.csv,text/csv,.json,application/json'
                    : '.json,application/json'
                }
                className="kb-plane-file-input"
                data-testid="file-input"
                onChange={handleFileChange}
              />
              <div className="kb-plane-dropzone-text">
                {fileName ? (
                  <strong>Loaded: {fileName}</strong>
                ) : (
                  `Drag and drop ${sourceName} export ${source === 'linear' ? 'JSON or CSV' : 'JSON'} file here, or click to browse`
                )}
              </div>
              <div className="kb-plane-dropzone-hint">
                {source === 'plane' &&
                  'Supports single-file Plane JSON export bundles containing projects, states, issues, and cycles.'}
                {source === 'jira' &&
                  'Supports Jira Cloud and Server/DC JSON export bundles with issue history, comments, and attachments.'}
                {source === 'github' &&
                  'Supports GitHub Issues JSON export bundles with labels, milestones, and issue relationships.'}
                {source === 'linear' &&
                  'Supports Linear JSON and CSV issue export files with comments and relations.'}
              </div>
            </div>
          ) : (
            <div>
              <textarea
                className="kb-plane-textarea"
                data-testid="paste-textarea"
                placeholder={
                  source === 'linear'
                    ? 'Paste raw Linear export JSON or CSV here... e.g. ID,Title,Status or {"issues": [...]}'
                    : `Paste raw ${sourceName} export JSON here... e.g. { "issues": [...] }`
                }
                value={rawJson}
                onChange={handlePasteChange}
              />
            </div>
          )}

          {/* Parsed Entity Metrics Preview */}
          {entityCounts !== null && (
            <div data-testid="entity-metrics-preview">
              <h3 className="kb-plane-section-title kb-plane-metrics-heading">
                Detected Bundle Entities
              </h3>
              <div className="kb-plane-stats-grid">
                <div className="kb-plane-stat-card" data-testid="stat-projects">
                  <div className="kb-plane-stat-val">{entityCounts.projects}</div>
                  <div className="kb-plane-stat-label">Projects</div>
                </div>
                <div className="kb-plane-stat-card" data-testid="stat-states">
                  <div className="kb-plane-stat-val">{entityCounts.states}</div>
                  <div className="kb-plane-stat-label">States</div>
                </div>
                <div className="kb-plane-stat-card" data-testid="stat-issues">
                  <div className="kb-plane-stat-val">{entityCounts.issues}</div>
                  <div className="kb-plane-stat-label">Issues</div>
                </div>
                <div className="kb-plane-stat-card" data-testid="stat-cycles">
                  <div className="kb-plane-stat-val">{entityCounts.cycles}</div>
                  <div className="kb-plane-stat-label">Cycles</div>
                </div>
                <div className="kb-plane-stat-card" data-testid="stat-modules">
                  <div className="kb-plane-stat-val">{entityCounts.modules}</div>
                  <div className="kb-plane-stat-label">Modules</div>
                </div>
                <div className="kb-plane-stat-card" data-testid="stat-comments">
                  <div className="kb-plane-stat-val">{entityCounts.comments}</div>
                  <div className="kb-plane-stat-label">Comments</div>
                </div>
                <div className="kb-plane-stat-card" data-testid="stat-members">
                  <div className="kb-plane-stat-val">{entityCounts.members}</div>
                  <div className="kb-plane-stat-label">Members</div>
                </div>
              </div>
            </div>
          )}

          <div className="kb-plane-field">
            <div className="kb-form-label-row">
              <label htmlFor="target-ws-slug" className="kb-plane-field-label">
                <span>Target Workspace Slug (Optional, defaults to active workspace):</span>
              </label>
              <FieldHelpHint
                title="Target Workspace Slug"
                summary="Target workspace identifier where imported entities and work items are placed. Resolves caller active workspace by default, or validates that the specified slug exists."
                defaultValue="Caller active workspace"
                validValues={[
                  'URL-safe lowercase slug (e.g. my-workspace)',
                  'Defaults to active caller workspace if omitted',
                ]}
                caution="Target workspace must exist prior to executing live import."
                docHref="/docs/multi-source-migration-and-key-alias-redirects#setting-by-setting-technical-reference"
                testId="target-ws-slug-help"
                forControlId="target-ws-slug"
              />
            </div>
            <input
              id="target-ws-slug"
              type="text"
              className="kb-plane-textarea kb-plane-input-control"
              data-testid="target-ws-slug-input"
              aria-describedby="target-ws-slug-helper"
              placeholder="e.g. my-workspace"
              value={workspaceSlug}
              onChange={(e) => {
                setWorkspaceSlug(e.target.value);
              }}
            />
            <span id="target-ws-slug-helper" className="kb-plane-field-helper">
              Defaults to active workspace if omitted. Workspace resolution validates existence before live import.
            </span>
          </div>

          {source !== 'plane' && (
            <div className="kb-plane-field">
              <div className="kb-form-label-row">
                <label htmlFor="target-proj-key" className="kb-plane-field-label">
                  <span>
                    Target Project Key (Optional, default{' '}
                    {source === 'jira' ? 'JIRA' : source === 'github' ? 'GH' : 'LIN'}):
                  </span>
                </label>
                <FieldHelpHint
                  title="Target Project Key"
                  summary="Project key prefix for imported work items. Automatically creates the target project if absent and registers permanent legacy issue key alias redirects in the Universal Object Graph."
                  defaultValue={source === 'jira' ? 'JIRA' : source === 'github' ? 'GH' : 'LIN'}
                  validValues={['2 to 10 uppercase alphanumeric characters (e.g. JIRA, GH, LIN)']}
                  example={source === 'jira' ? 'JIRA' : source === 'github' ? 'GH' : 'LIN'}
                  docHref="/docs/multi-source-migration-and-key-alias-redirects#legacy-key-alias-routing-and-http-308-permalinks"
                  testId="target-project-key-help"
                  forControlId="target-proj-key"
                />
              </div>
              <input
                id="target-proj-key"
                type="text"
                className="kb-plane-textarea kb-plane-input-control"
                data-testid="target-project-key-input"
                aria-describedby="target-proj-key-helper"
                placeholder={source === 'jira' ? 'JIRA' : source === 'github' ? 'GH' : 'LIN'}
                value={projectKey}
                onChange={(e) => {
                  setProjectKey(e.target.value);
                }}
              />
              <span id="target-proj-key-helper" className="kb-plane-field-helper">
                Defaults to {source === 'jira' ? 'JIRA' : source === 'github' ? 'GH' : 'LIN'} if omitted. Auto-creates absent projects and establishes key alias redirects.
              </span>
            </div>
          )}

          <div className="kb-plane-advanced-wrap">
            <AdvancedSection
              title="Advanced Import Options"
              summary="User identity mapping and custom member attribution overrides"
              testId="advanced-import-options"
              activeOverridesCount={userMappingJson.trim() ? 1 : 0}
            >
              <div className="kb-plane-field">
                <div className="kb-form-label-row">
                  <label htmlFor="import-user-mapping" className="kb-plane-field-label">
                    <span>Custom User Mapping JSON (Optional):</span>
                  </label>
                  <FieldHelpHint
                    title="User Identity Mapping"
                    summary="Optional JSON object mapping legacy source user IDs or emails to local usernames or handles."
                    defaultValue="None (unmapped members recorded in diff report)"
                    example='{"legacy-uuid-or-email": "@current_user"}'
                    docHref="/docs/multi-source-migration-and-key-alias-redirects#setting-by-setting-technical-reference"
                    testId="import-user-mapping-help"
                    forControlId="import-user-mapping"
                  />
                </div>
                <textarea
                  id="import-user-mapping"
                  className="kb-plane-textarea kb-plane-user-mapping-textarea"
                  aria-describedby="import-user-mapping-helper"
                  placeholder={'{\n  "legacy-uuid-or-email": "@current_user"\n}'}
                  data-testid="import-user-mapping-json"
                  value={userMappingJson}
                  onChange={(e) => {
                    const val = e.target.value;
                    setUserMappingJson(val);
                    try {
                      parseUserMap(val);
                    } catch {
                      // Handled by parseUserMap state
                    }
                  }}
                />
                <span id="import-user-mapping-helper" className="kb-plane-field-helper">
                  Optional JSON mapping source platform UUIDs or emails to local accounts.
                </span>
                {userMappingError && (
                  <div
                    className="kb-plane-field-error"
                    data-testid="import-user-mapping-error"
                  >
                    {userMappingError}
                  </div>
                )}
              </div>
            </AdvancedSection>
          </div>

          <div className="kb-plane-btn-row">
            <button
              type="button"
              className="kb-plane-btn kb-plane-btn-primary"
              data-testid="run-dry-run-btn"
              disabled={loading}
              onClick={() => {
                void handleRunDryRun();
              }}
            >
              {loading ? 'Simulating Dry-Run...' : 'Stage 1: Preview Dry-Run Diff'}
            </button>
          </div>
        </section>
      )}

      {/* Stage 1: Dry-Run Preview */}
      {stage === 'preview' && diffReport !== null && (
        <section className="kb-plane-section" data-testid="dry-run-preview-section">
          <h2 className="kb-plane-section-title">
            <EmojiHint kind="sparkle" /> Stage 1: Dry-Run Simulation Preview
          </h2>
          <p className="kb-plane-import-subtitle">
            Simulation completed with zero database mutations. Review the diff impact and warnings
            below before executing live transaction migration.
          </p>

          <div className="kb-plane-diff-grid">
            <div
              className="kb-plane-diff-card kb-plane-diff-card-create"
              data-testid="diff-to-create"
            >
              <div className="kb-plane-diff-val">{diffReport.to_create}</div>
              <div className="kb-plane-diff-label">Issues To Create</div>
            </div>
            <div
              className="kb-plane-diff-card kb-plane-diff-card-update"
              data-testid="diff-to-update"
            >
              <div className="kb-plane-diff-val">{diffReport.to_update}</div>
              <div className="kb-plane-diff-label">Issues To Update</div>
            </div>
            <div
              className="kb-plane-diff-card kb-plane-diff-card-unchanged"
              data-testid="diff-unchanged"
            >
              <div className="kb-plane-diff-val">{diffReport.unchanged}</div>
              <div className="kb-plane-diff-label">Issues Unchanged</div>
            </div>
            <div
              className="kb-plane-diff-card kb-plane-diff-card-sequence"
              data-testid="diff-sequence"
            >
              <div className="kb-plane-diff-val">{diffReport.sequence_high_water_mark}</div>
              <div className="kb-plane-diff-label">Sequence Watermark</div>
            </div>
          </div>

          {diffReport.warnings.length > 0 && (
            <div className="kb-plane-warnings-box" data-testid="warnings-box">
              <div className="kb-plane-warnings-title">
                Warnings ({diffReport.warnings.length}):
              </div>
              <ul className="kb-plane-warnings-list">
                {diffReport.warnings.map((warn, i) => (
                  <li key={i}>{warn}</li>
                ))}
              </ul>
            </div>
          )}

          {diffReport.unmapped_members.length > 0 && (
            <div className="kb-plane-warnings-box" data-testid="unmapped-members-box">
              <div className="kb-plane-warnings-title">
                Unmapped Member IDs ({diffReport.unmapped_members.length}):
              </div>
              <ul className="kb-plane-warnings-list">
                {diffReport.unmapped_members.map((mem, i) => (
                  <li key={i}>{mem}</li>
                ))}
              </ul>
            </div>
          )}

          <div className="kb-plane-btn-row">
            <button
              type="button"
              className="kb-plane-btn kb-plane-btn-secondary"
              data-testid="back-to-input-btn"
              onClick={handleReset}
            >
              Back to Input
            </button>
            <button
              type="button"
              className="kb-plane-btn kb-plane-btn-execute"
              data-testid="execute-import-btn"
              disabled={loading}
              onClick={() => {
                void handleExecuteImport();
              }}
            >
              Stage 2: Execute Live Import
            </button>
          </div>
        </section>
      )}

      {/* Stage 2: Executing Progress */}
      {stage === 'executing' && (
        <section className="kb-plane-section" data-testid="executing-section">
          <h2 className="kb-plane-section-title">
            <EmojiHint kind="sparkle" /> Executing Live Migration...
          </h2>
          <p className="kb-plane-import-subtitle">
            Applying entities, mapping states, creating object links, and updating sequence counters
            inside an isolated transaction. Please wait.
          </p>
          <div className="kb-plane-progress-wrap" data-testid="progress-bar">
            <div className="kb-plane-progress-bar" />
          </div>
        </section>
      )}

      {/* Stage 3: Done Summary */}
      {stage === 'done' && diffReport !== null && (
        <section className="kb-plane-section" data-testid="import-done-section">
          <div
            className="kb-plane-alert kb-plane-alert-success"
            role="status"
            data-testid="success-banner"
          >
            {sourceName} export migration completed successfully!
          </div>

          <h2 className="kb-plane-section-title">
            <EmojiHint kind="gateApproved" /> Migration Execution Summary
          </h2>

          <div className="kb-plane-diff-grid">
            <div className="kb-plane-diff-card kb-plane-diff-card-create">
              <div className="kb-plane-diff-val">{diffReport.to_create}</div>
              <div className="kb-plane-diff-label">Created Issues</div>
            </div>
            <div className="kb-plane-diff-card kb-plane-diff-card-update">
              <div className="kb-plane-diff-val">{diffReport.to_update}</div>
              <div className="kb-plane-diff-label">Updated Issues</div>
            </div>
            <div className="kb-plane-diff-card kb-plane-diff-card-unchanged">
              <div className="kb-plane-diff-val">{diffReport.unchanged}</div>
              <div className="kb-plane-diff-label">Unchanged Issues</div>
            </div>
            <div className="kb-plane-diff-card kb-plane-diff-card-sequence">
              <div className="kb-plane-diff-val">{diffReport.sequence_high_water_mark}</div>
              <div className="kb-plane-diff-label">Sequence Watermark</div>
            </div>
          </div>

          <div className="kb-plane-btn-row">
            <button
              type="button"
              className="kb-plane-btn kb-plane-btn-primary"
              data-testid="import-another-btn"
              onClick={handleReset}
            >
              Import Another Bundle
            </button>
            <Link
              to="/admin/mcp"
              className="kb-plane-btn kb-plane-btn-secondary"
              data-testid="return-admin-btn"
            >
              Return to MCP & Governance
            </Link>
          </div>
        </section>
      )}

      {/* Portable Workspace Export Panel */}
      <section
        className="kb-plane-section kb-plane-export-section"
        data-testid="portable-export-panel"
      >
        <h2 className="kb-plane-section-title">
          <EmojiHint kind="sparkle" /> Portable Workspace Export
        </h2>
        <p className="kb-plane-import-subtitle">
          Generate and download a deterministic, cryptographically hashed portable workspace bundle
          (.tar.gz) containing canonical entities, markdown docs, pages, stickies, and verified
          SHA-256 manifests.
        </p>

        {exportError && (
          <div
            className="kb-plane-alert kb-plane-alert-error"
            role="alert"
            data-testid="export-error-alert"
          >
            {exportError}
          </div>
        )}
        {exportSuccess && (
          <div
            className="kb-plane-alert kb-plane-alert-success"
            role="status"
            data-testid="export-success-alert"
          >
            {exportSuccess}
          </div>
        )}

        <div className="kb-plane-export-form">
          <div className="kb-plane-field">
            <div className="kb-form-label-row">
              <label htmlFor="export-workspace-slug" className="kb-plane-field-label">
                <span>Export Workspace Slug (Optional, defaults to active workspace):</span>
              </label>
              <FieldHelpHint
                title="Export Workspace Slug"
                summary="Organization workspace slug identifier to export into a portable tar.gz archive. Resolves active caller workspace if omitted."
                defaultValue="Caller active workspace"
                validValues={['URL-safe lowercase slug (e.g. current-workspace)']}
                docHref="/docs/multi-source-migration-and-key-alias-redirects#portable-workspace-bundles-targz"
                testId="export-workspace-slug-help"
                forControlId="export-workspace-slug"
              />
            </div>
            <input
              id="export-workspace-slug"
              type="text"
              className="kb-plane-textarea kb-plane-export-input"
              data-testid="export-workspace-slug-input"
              aria-describedby="export-workspace-slug-helper"
              placeholder="e.g. current-workspace"
              value={exportWorkspaceSlug}
              onChange={(e) => {
                setExportWorkspaceSlug(e.target.value);
              }}
            />
            <span id="export-workspace-slug-helper" className="kb-plane-field-helper">
              Defaults to active workspace if omitted.
            </span>
          </div>

          <label className="kb-plane-checkbox-label">
            <input
              type="checkbox"
              data-testid="export-scrub-checkbox"
              checked={exportScrub}
              onChange={(e) => {
                setExportScrub(e.target.checked);
              }}
            />
            <span>Scrub secrets and sensitive tokens from markdown</span>
          </label>

          <div className="kb-plane-btn-row kb-plane-export-btn-row">
            <button
              type="button"
              className="kb-plane-btn kb-plane-btn-primary"
              data-testid="export-download-btn"
              disabled={exportLoading}
              onClick={() => void handleTriggerExport()}
            >
              {exportLoading
                ? 'Generating Export Bundle...'
                : 'Download Portable Bundle (.tar.gz)'}
            </button>
          </div>
        </div>
      </section>
    </div>
  );
}
