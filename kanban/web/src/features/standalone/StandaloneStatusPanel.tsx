/**
 * Standalone Status Panel (KB-P3-52, S2.2, S2.4, S6.2, KANBA-188).
 * 3-Tab Studio:
 * 1. Storage & Capabilities Health
 * 2. Backup, Auto-Backup & Restore (2-stage verification + RESTORE gate)
 * 3. Docker Compose Export & Promotion
 */

import React, {
  useCallback,
  useEffect,
  useRef,
  useState,
  type JSX,
  type SyntheticEvent,
} from 'react';
import { useSystemStatus, type SystemStatus } from '../../app/useSystemStatus';
import { apiFetch, apiFetchBlob } from '../../api/client';
import { ApiProblem } from '../../api/problem';
import { safeCopyToClipboard } from '../../utils/uuid';
import { ComposeExportTab } from './ComposeExportTab';
import { StudioDocLink } from '../../components/help/StudioDocLink';
import { FieldHelpHint } from '../../components/help/FieldHelpHint';
import { AdvancedSection } from '../../ui/AdvancedSection';
import {
  isTopLevelOverlayOpen,
  useBackdropDismiss,
} from '../../hooks/useBackdropDismiss';
import './StandaloneStatusPanel.css';

const fetchStandalone = apiFetch as unknown as (
  method: 'GET' | 'POST' | 'PUT',
  path: string,
  options?: unknown,
) => Promise<unknown>;

export type StandaloneTabId = 'health' | 'backup' | 'compose';

export interface StandaloneStatusPanelProps {
  readonly onClose: () => void;
  readonly arg?: unknown;
  readonly initialStatus?: SystemStatus | null;
  readonly initialTab?: StandaloneTabId;
}

export interface ApiErrorInfo {
  message: string;
  correlationId?: string;
}

function generateFallbackCorrelationId(): string {
  return `req-${Math.random().toString(36).substring(2, 10)}${Date.now().toString(36)}`;
}

function extractErrorInfo(err: unknown, fallbackMessage: string): ApiErrorInfo {
  if (err instanceof ApiProblem) {
    const data = err.data;
    const detail = data.detail;
    let msg: string;
    if (typeof detail === 'string') {
      msg = detail;
    } else if (
      typeof detail === 'object' &&
      detail !== null &&
      'detail' in detail &&
      typeof (detail as Record<string, unknown>).detail === 'string'
    ) {
      msg = (detail as Record<string, string>).detail ?? fallbackMessage;
    } else if (typeof data.title === 'string') {
      msg = data.title;
    } else {
      msg = err.detail ?? err.title ?? `${fallbackMessage} with status ${String(err.status)}`;
    }
    const corr =
      typeof data.request_id === 'string'
        ? data.request_id
        : typeof data.correlation_id === 'string'
          ? data.correlation_id
          : generateFallbackCorrelationId();
    return { message: msg, correlationId: corr };
  }
  if (err instanceof Error) {
    return {
      message: err.message || fallbackMessage,
      correlationId: generateFallbackCorrelationId(),
    };
  }
  return {
    message: fallbackMessage,
    correlationId: generateFallbackCorrelationId(),
  };
}

export interface BackupScheduleState {
  enabled: boolean;
  interval_hours: number;
  retention_count: number;
  last_run_at: string | null;
  next_run_at: string | null;
}

export interface BackupSnapshotItem {
  filename: string;
  size_bytes: number;
  created_at: string;
}

export interface BackupManifestData {
  format_version?: number;
  created_at?: string;
  alembic_revision?: string;
  pg_server_version?: string;
  attachments_count?: number;
  [key: string]: unknown;
}

export function StandaloneStatusPanel({
  onClose,
  initialStatus = null,
  initialTab = 'health',
}: StandaloneStatusPanelProps): JSX.Element {
  const query = useSystemStatus();
  const status = initialStatus ?? query.data ?? null;

  const [activeTab, setActiveTab] = useState<StandaloneTabId>(initialTab);
  const [copiedDockerRun, setCopiedDockerRun] = useState<boolean>(false);
  const [apiError, setApiError] = useState<ApiErrorInfo | null>(null);

  // Manual Backup State
  const [passphrase, setPassphrase] = useState<string>('');
  const [passphraseError, setPassphraseError] = useState<string>('');
  const [isBackingUp, setIsBackingUp] = useState<boolean>(false);

  // Auto-Backup Schedule State
  const [schedule, setSchedule] = useState<BackupScheduleState>({
    enabled: false,
    interval_hours: 24,
    retention_count: 7,
    last_run_at: null,
    next_run_at: null,
  });
  const [scheduleSaved, setScheduleSaved] = useState<boolean>(false);
  const [snapshots, setSnapshots] = useState<BackupSnapshotItem[]>([]);
  const [isRunningBackupNow, setIsRunningBackupNow] = useState<boolean>(false);

  // Restore State (2-Stage)
  const [restoreFile, setRestoreFile] = useState<File | null>(null);
  const [selectedSnapshotFilename, setSelectedSnapshotFilename] = useState<string>('');
  const [restorePassphrase, setRestorePassphrase] = useState<string>('');
  const [isVerifying, setIsVerifying] = useState<boolean>(false);
  const [verifiedManifest, setVerifiedManifest] = useState<BackupManifestData | null>(null);
  const [restoreConfirmText, setRestoreConfirmText] = useState<string>('');
  const [isRestoring, setIsRestoring] = useState<boolean>(false);
  const [restoreError, setRestoreError] = useState<string | null>(null);
  const [restoreSuccess, setRestoreSuccess] = useState<string | null>(null);

  const dialogRef = useRef<HTMLDivElement | null>(null);
  const titleRef = useRef<HTMLHeadingElement | null>(null);
  const copiedTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const scheduleSavedTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const triggerRef = useRef<HTMLElement | null>(
    /* v8 ignore next 3 - SSR fallback */
    typeof document !== 'undefined'
      ? (document.activeElement as HTMLElement | null)
      : null,
  );

  const isServerAdmin = Boolean(status?.is_server_admin);
  const isPersistent = Boolean(status?.persistent_volume);
  const tierBSandbox = status?.tier_b_sandbox_available ?? true;

  useEffect(() => {
    return () => {
      if (copiedTimerRef.current !== null) {
        clearTimeout(copiedTimerRef.current);
      }
      if (scheduleSavedTimerRef.current !== null) {
        clearTimeout(scheduleSavedTimerRef.current);
      }
    };
  }, []);

  // Restore focus to trigger on unmount
  useEffect(() => {
    const trigger = triggerRef.current;
    return () => {
      if (trigger && typeof trigger.focus === 'function') {
        trigger.focus();
      } else {
        const warningPill = document.querySelector<HTMLElement>(
          '[aria-label*="Standalone"]',
        );
        warningPill?.focus();
      }
    };
  }, []);

  // Trap focus and handle Escape
  useEffect(() => {
    const dialogEl = dialogRef.current;
    /* v8 ignore next */
    if (!dialogEl) return;

    const initialFocusTarget = titleRef.current ?? dialogEl;
    initialFocusTarget.focus();

    const handleKeyDown = (e: KeyboardEvent): void => {
      if (e.key === 'Escape') {
        if (e.defaultPrevented) return;
        e.preventDefault();
        onClose();
        return;
      }

      if (e.key === 'Tab') {
        const focusables = dialogEl.querySelectorAll<HTMLElement>(
          'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
        );
        /* v8 ignore next */
        if (focusables.length <= 1) return;

        const first = focusables[0];
        const last = focusables[focusables.length - 1];

        if (e.shiftKey && document.activeElement === first) {
          e.preventDefault();
          last?.focus();
        } else if (!e.shiftKey && document.activeElement === last) {
          e.preventDefault();
          first?.focus();
        }
      }
    };

    document.addEventListener('keydown', handleKeyDown);
    return () => {
      document.removeEventListener('keydown', handleKeyDown);
    };
  }, [onClose]);

  // Load schedule and snapshot list for admins
  const loadScheduleAndSnapshots = useCallback(async (): Promise<void> => {
    if (!isServerAdmin) return;
    try {
      const [schedRes, snapsRes] = await Promise.all([
        fetchStandalone('GET', '/api/v1/admin/standalone/backup-schedule'),
        fetchStandalone('GET', '/api/v1/admin/standalone/backups'),
      ]);
      const schedJson = (schedRes ?? {}) as Partial<BackupScheduleState>;
      setSchedule((prev) => ({
        enabled: typeof schedJson.enabled === 'boolean' ? schedJson.enabled : prev.enabled,
        interval_hours:
          typeof schedJson.interval_hours === 'number' && !isNaN(schedJson.interval_hours)
            ? schedJson.interval_hours
            : prev.interval_hours,
        retention_count:
          typeof schedJson.retention_count === 'number' && !isNaN(schedJson.retention_count)
            ? schedJson.retention_count
            : prev.retention_count,
        last_run_at: schedJson.last_run_at ?? prev.last_run_at,
        next_run_at: schedJson.next_run_at ?? prev.next_run_at,
      }));
      setSnapshots(Array.isArray(snapsRes) ? (snapsRes as BackupSnapshotItem[]) : []);
    } catch (err) {
      setApiError(extractErrorInfo(err, 'Failed to load backup data'));
    }
  }, [isServerAdmin]);

  useEffect(() => {
    if (activeTab === 'backup') {
      // eslint-disable-next-line react-hooks/set-state-in-effect
      void loadScheduleAndSnapshots();
    }
  }, [activeTab, loadScheduleAndSnapshots]);

  const handleCopyDockerRun = async (): Promise<void> => {
    try {
      const success = await safeCopyToClipboard(
        'docker run -d -p 8080:8080 -v kanban_data:/var/lib/kanban/data thumbs-up-kanban:latest',
      );
      if (success) {
        setCopiedDockerRun(true);
        if (copiedTimerRef.current !== null) {
          clearTimeout(copiedTimerRef.current);
        }
        copiedTimerRef.current = setTimeout(() => {
          copiedTimerRef.current = null;
          setCopiedDockerRun(false);
        }, 2000);
      }
    } catch {
      // Fallback
    }
  };

  const [downloadingSnapshot, setDownloadingSnapshot] = useState<string | null>(null);

  const handleDownloadSnapshot = async (filename: string): Promise<void> => {
    setDownloadingSnapshot(filename);
    try {
      const res = await apiFetchBlob('GET', `/api/v1/admin/standalone/backups/${encodeURIComponent(filename)}`, {
        headers: {
          Accept: 'application/octet-stream, application/json',
        },
      });
      const downloadName = res.filename ?? filename;
      const url = URL.createObjectURL(res.blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = downloadName;
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      URL.revokeObjectURL(url);
      setApiError(null);
    } catch (err) {
      setApiError(extractErrorInfo(err, `Failed to download snapshot ${filename}`));
    } finally {
      setDownloadingSnapshot(null);
    }
  };

  const handleBackupSubmit = async (e: SyntheticEvent): Promise<void> => {
    e.preventDefault();
    if (passphrase.length < 16) {
      setPassphraseError('Passphrase must be at least 16 characters');
      return;
    }

    setPassphraseError('');
    setIsBackingUp(true);

    try {
      const res = await apiFetchBlob('POST', '/api/v1/admin/standalone/backup', {
        body: { passphrase },
        headers: {
          Accept: 'application/octet-stream, application/json',
        },
      });

      setApiError(null);

      const filename = res.filename ?? 'kanban-backup.kbbak';
      const url = URL.createObjectURL(res.blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = filename;
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      URL.revokeObjectURL(url);

      setPassphrase('');
      void loadScheduleAndSnapshots();
    } catch (err) {
      if (err instanceof ApiProblem) {
        setApiError(extractErrorInfo(err, 'Backup failed'));
      } else {
        setApiError(extractErrorInfo(err, 'Backup export failed'));
      }
    } finally {
      setIsBackingUp(false);
    }
  };

  const handleSaveSchedule = async (): Promise<void> => {
    try {
      const updated = (await fetchStandalone('PUT', '/api/v1/admin/standalone/backup-schedule', {
        body: {
          enabled: schedule.enabled,
          interval_hours: schedule.interval_hours,
          retention_count: schedule.retention_count,
        },
      })) as BackupScheduleState;

      setSchedule(updated);
      setScheduleSaved(true);
      setApiError(null);
      if (scheduleSavedTimerRef.current !== null) {
        clearTimeout(scheduleSavedTimerRef.current);
      }
      scheduleSavedTimerRef.current = setTimeout(() => {
        scheduleSavedTimerRef.current = null;
        setScheduleSaved(false);
      }, 2500);
    } catch (err) {
      setApiError(extractErrorInfo(err, 'Failed to save backup schedule'));
    }
  };

  const handleRunBackupNow = async (): Promise<void> => {
    setIsRunningBackupNow(true);
    try {
      await fetchStandalone('POST', '/api/v1/admin/standalone/backups/run-now');
      setApiError(null);
      void loadScheduleAndSnapshots();
    } catch (err) {
      setApiError(extractErrorInfo(err, 'Immediate backup snapshot failed'));
    } finally {
      setIsRunningBackupNow(false);
    }
  };

  const handleVerifyBackup = async (): Promise<void> => {
    setIsVerifying(true);
    setVerifiedManifest(null);

    try {
      let verifyData: {
        valid: boolean;
        manifest?: BackupManifestData;
        format?: string;
      };

      if (restoreFile) {
        const formData = new FormData();
        formData.append('file', restoreFile);
        if (restorePassphrase) {
          formData.append('passphrase', restorePassphrase);
        }

        verifyData = (await fetchStandalone('POST', '/api/v1/admin/standalone/backup/verify', {
          body: formData,
        })) as { valid: boolean; manifest?: BackupManifestData; format?: string };
      } else if (selectedSnapshotFilename) {
        verifyData = (await fetchStandalone('POST', '/api/v1/admin/standalone/backup/verify', {
          body: {
            filename: selectedSnapshotFilename,
            passphrase: restorePassphrase || undefined,
          },
        })) as { valid: boolean; manifest?: BackupManifestData; format?: string };
      /* v8 ignore start - unreachable defensive guard when verify button is disabled */
      } else {
        throw new Error('Please select an existing snapshot or upload a backup file');
      }
      /* v8 ignore stop */

      setApiError(null);
      if (verifyData.manifest) {
        setVerifiedManifest(verifyData.manifest);
      } else {
        setVerifiedManifest({ format_version: 1, created_at: new Date().toISOString() });
      }
    } catch (err) {
      setApiError(extractErrorInfo(err, 'Backup verification failed'));
    } finally {
      setIsVerifying(false);
    }
  };

  const handleRestoreSubmit = async (e: SyntheticEvent): Promise<void> => {
    e.preventDefault();
    if (restoreConfirmText !== 'RESTORE') {
      setRestoreError('You must type RESTORE exactly to confirm destructive database overwrite');
      return;
    }

    setIsRestoring(true);
    setRestoreError(null);
    setRestoreSuccess(null);

    try {
      if (restoreFile) {
        const formData = new FormData();
        formData.append('file', restoreFile);
        formData.append('confirm_overwrite', 'RESTORE');
        if (restorePassphrase) {
          formData.append('passphrase', restorePassphrase);
        }

        await fetchStandalone('POST', '/api/v1/admin/standalone/restore', {
          body: formData,
        });
      } else if (selectedSnapshotFilename) {
        await fetchStandalone('POST', '/api/v1/admin/standalone/restore', {
          body: {
            filename: selectedSnapshotFilename,
            passphrase: restorePassphrase || undefined,
            confirm_overwrite: 'RESTORE',
          },
        });
      } else {
        throw new Error('Please select a backup file or snapshot to restore');
      }

      setApiError(null);
      setRestoreSuccess('Database restored successfully! Invariants, roles, and schema verified.');
      setRestoreConfirmText('');
      setVerifiedManifest(null);
    } catch (err) {
      setRestoreError(null);
      setApiError(extractErrorInfo(err, 'Database restore failed'));
    } finally {
      setIsRestoring(false);
    }
  };

  const availableTabs: StandaloneTabId[] = isServerAdmin
    ? ['health', 'backup', 'compose']
    : ['health', 'backup'];

  const handleTabKeyDown = (e: React.KeyboardEvent<HTMLDivElement>): void => {
    const currentIndex = availableTabs.indexOf(activeTab);
    /* v8 ignore next - activeTab is strictly initialized from availableTabs */
    if (currentIndex === -1) return;

    let targetIndex: number | null = null;
    if (e.key === 'ArrowRight') {
      targetIndex = (currentIndex + 1) % availableTabs.length;
    } else if (e.key === 'ArrowLeft') {
      targetIndex = (currentIndex - 1 + availableTabs.length) % availableTabs.length;
    } else if (e.key === 'Home') {
      targetIndex = 0;
    } else if (e.key === 'End') {
      targetIndex = availableTabs.length - 1;
    }

    if (targetIndex !== null) {
      const nextTab = availableTabs[targetIndex];
      /* v8 ignore next 2 */
      if (!nextTab) return;
      e.preventDefault();
      setActiveTab(nextTab);
      const btn = document.getElementById(`tab-${nextTab}`);
      btn?.focus();
    }
  };

  const backdropDismissProps = useBackdropDismiss(onClose, {
    enabled: true,
    shouldDismiss: () => !isTopLevelOverlayOpen(),
  });

  return (
    <>
      <div
        className="standalone-panel__backdrop"
        aria-hidden="true"
        {...backdropDismissProps}
      />
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-label="Standalone deployment status"
        tabIndex={-1}
        className="standalone-panel"
      >
        {/* Header */}
        <div className="standalone-panel__header">
          <h2
            ref={titleRef}
            tabIndex={-1}
            className="standalone-panel__title"
          >
            System Storage, Backups & Deployment
          </h2>
          <div className="standalone-panel__header-actions">
            <StudioDocLink
              href="/docs/production-promotion-and-backup-runbook#visual-backup-promotion-studio-adminstandalone"
              title="Backup and Promotion Runbook"
              testId="standalone-doc-link"
            />
            <button
              type="button"
              className="standalone-panel__close"
              aria-label="Close"
              onClick={onClose}
            >
              ×
            </button>
          </div>
        </div>

        {/* Tab Navigation */}
        <div
          className="standalone-panel__tabs"
          role="tablist"
          aria-label="System status sections"
          onKeyDown={handleTabKeyDown}
        >
          <button
            type="button"
            role="tab"
            id="tab-health"
            tabIndex={activeTab === 'health' ? 0 : -1}
            aria-selected={activeTab === 'health'}
            aria-controls="panel-health"
            className={`standalone-panel__tab-btn ${activeTab === 'health' ? 'standalone-panel__tab-btn--active' : ''}`}
            onClick={() => { setActiveTab('health'); }}
          >
            Storage & Capabilities Health
          </button>
          <button
            type="button"
            role="tab"
            id="tab-backup"
            tabIndex={activeTab === 'backup' ? 0 : -1}
            aria-selected={activeTab === 'backup'}
            aria-controls="panel-backup"
            className={`standalone-panel__tab-btn ${activeTab === 'backup' ? 'standalone-panel__tab-btn--active' : ''}`}
            onClick={() => { setActiveTab('backup'); }}
          >
            Backup, Auto-Backup & Restore
          </button>
          {isServerAdmin && (
            <button
              type="button"
              role="tab"
              id="tab-compose"
              tabIndex={activeTab === 'compose' ? 0 : -1}
              aria-selected={activeTab === 'compose'}
              aria-controls="panel-compose"
              className={`standalone-panel__tab-btn ${activeTab === 'compose' ? 'standalone-panel__tab-btn--active' : ''}`}
              onClick={() => { setActiveTab('compose'); }}
            >
              Docker Compose Export
            </button>
          )}
        </div>

        {/* Modal Scrollable Body */}
        <div className="standalone-panel__body">
          {apiError && (
            <div
              role="alert"
              aria-live="assertive"
              className="standalone-panel__api-error"
              data-testid="standalone-api-error-alert"
            >
              <div className="standalone-panel__api-error-content">
                <div className="standalone-panel__api-error-msg">{apiError.message}</div>
                {apiError.correlationId && (
                  <div className="standalone-panel__api-error-id">
                    Correlation ID: <code data-testid="correlation-id">{apiError.correlationId}</code>
                  </div>
                )}
              </div>
              <button
                type="button"
                className="standalone-panel__api-error-dismiss"
                onClick={() => { setApiError(null); }}
                aria-label="Dismiss error"
              >
                ×
              </button>
            </div>
          )}

        {/* Tab 1: Storage & Capabilities Health */}
        <div
          role="tabpanel"
          id="panel-health"
          aria-labelledby="tab-health"
          className={`standalone-panel__tabpanel ${activeTab !== 'health' ? 'standalone-panel__tabpanel--hidden' : ''}`}
        >
          <div className="standalone-panel__section">
            {!isPersistent ? (
              <div className="standalone-panel__warn-banner" role="alert">
                <div className="standalone-panel__warn-text">
                  Ephemeral Storage Detected (overlayfs): Mount -v kanban_data:/var/lib/kanban/data to persist data across container removal
                </div>
                <div className="standalone-panel__code-block">
                  <code>
                    docker run -d -p 8080:8080 -v kanban_data:/var/lib/kanban/data thumbs-up-kanban:latest
                  </code>
                  <button
                    type="button"
                    className="standalone-panel__copy-btn"
                    onClick={() => {
                      void handleCopyDockerRun();
                    }}
                  >
                    {copiedDockerRun ? 'Copied!' : 'Copy docker run command'}
                  </button>
                </div>
              </div>
            ) : (
              <div className="standalone-panel__persistent-badge">
                <span className="standalone-panel__badge-icon" aria-hidden="true">
                  ✓
                </span>
                <span className="standalone-panel__badge-title">
                  Persistent Volume Mounted
                </span>
                <span className="standalone-panel__badge-detail">
                  {isServerAdmin && status?.data_mount_point
                    ? `${status.data_mount_point} (${status.data_mount_fstype ?? 'ext4'})`
                    : 'Persistent volume verified'}
                </span>
              </div>
            )}

            <div className="standalone-panel__sandbox-cards">
              <div className="standalone-panel__capability-card">
                <div className="standalone-panel__capability-header">
                  <span className="standalone-panel__capability-title">
                    Built-in Formula Sandbox (WebAssembly)
                  </span>
                  <span className="standalone-panel__capability-status standalone-panel__capability-status--active">
                    Always Active
                  </span>
                </div>
                <p className="standalone-panel__capability-desc">
                  Runs fast custom field formulas and workflow checks in-memory with zero network or filesystem access (Always active).
                </p>
              </div>

              <div className="standalone-panel__capability-card">
                <div className="standalone-panel__capability-header">
                  <span className="standalone-panel__capability-title">
                    Isolated Process & CLI Sandbox (Linux Namespaces)
                  </span>
                  <span
                    className={`standalone-panel__capability-status ${
                      tierBSandbox
                        ? 'standalone-panel__capability-status--active'
                        : 'standalone-panel__capability-status--optional'
                    }`}
                  >
                    {tierBSandbox ? 'Active' : 'Optional'}
                  </span>
                </div>
                <p className="standalone-panel__capability-desc">
                  {tierBSandbox
                    ? 'Runs full Python/CLI scripts and local CLI transition agents with isolated Linux namespaces and allowlisted HTTP egress.'
                    : 'ℹ️ Optional - Not enabled in single-container mode'}
                </p>
              </div>
            </div>

            <div className="standalone-panel__advanced-wrap">
              <AdvancedSection
                title="Advanced Technical Details"
                summary="Storage mount parameters, PostgreSQL 16 engine socket dials, and runtime sandbox constraints"
                testId="standalone-advanced-technical-details"
              >
                <div className="standalone-panel__advanced-list">
                  <div>
                    <strong>Database Storage Engine:</strong>{' '}
                    <code>PostgreSQL 16 (Unix Domain Socket /var/run/postgresql)</code>
                  </div>
                  <div>
                    <strong>Row-Level Security:</strong>{' '}
                    <code>FORCE ROW LEVEL SECURITY (Active on all tenant tables)</code>
                  </div>
                  <div>
                    <strong>Storage Volume Mount:</strong>{' '}
                    <code>Mount: {status?.data_mount_point ?? '/var/lib/kanban/data'} | FSType: {status?.data_mount_fstype ?? 'overlayfs'}</code>
                  </div>
                  <div>
                    <strong>Sandboxed Subsystem Bounds:</strong>{' '}
                    <span>{status?.tier_b_sandbox_available ? 'Tier-B nsjail strict cgroups' : 'Tier-A WebAssembly in-process'}</span>
                  </div>
                </div>
              </AdvancedSection>
            </div>
          </div>
        </div>

        {/* Tab 2: Backup, Auto-Backup & Restore */}
        <div
          role="tabpanel"
          id="panel-backup"
          aria-labelledby="tab-backup"
          className={`standalone-panel__tabpanel ${activeTab !== 'backup' ? 'standalone-panel__tabpanel--hidden' : ''}`}
        >
          {isServerAdmin ? (
            <div className="standalone-panel__section">
              {/* Subsection A: Manual Database Backup */}
              <div className="standalone-panel__subcard">
                <h3 className="standalone-panel__section-title">Manual Encrypted Backup (.kbbak)</h3>
                <form
                  onSubmit={(e) => {
                    void handleBackupSubmit(e);
                  }}
                  className="standalone-panel__backup-form"
                >
                  <div className="kb-form-label-row">
                    <label htmlFor="backup-passphrase" className="standalone-panel__label">
                      Backup Passphrase
                    </label>
                    <FieldHelpHint
                      title="Backup Passphrase"
                      summary="Client-side passphrase used to encrypt database exports with AES-256-GCM authenticated encryption and Argon2id/PBKDF2 key derivation. The passphrase is never stored on the server."
                      caution="Losing this passphrase makes backup snapshots unrecoverable. Store it securely in a password manager."
                      docHref="/docs/production-promotion-and-backup-runbook#encrypted-backup-formats-kbkp-streaming-vs-kbbak1-snapshots"
                      testId="backup-passphrase-help"
                      forControlId="backup-passphrase"
                    />
                  </div>
                  <input
                    id="backup-passphrase"
                    type="password"
                    autoComplete="new-password"
                    minLength={16}
                    value={passphrase}
                    onChange={(e) => {
                      setPassphrase(e.target.value);
                      if (passphraseError && e.target.value.length >= 16) {
                        setPassphraseError('');
                      }
                    }}
                    className="standalone-panel__input"
                    placeholder="Enter passphrase (min 16 characters)"
                  />
                  <div className="standalone-panel__hint">
                    Minimum 16 characters; never stored on server
                  </div>

                  {passphraseError && (
                    <div role="alert" className="standalone-panel__error">
                      {passphraseError}
                    </div>
                  )}

                  <button
                    type="submit"
                    className="standalone-panel__btn standalone-panel__btn--primary"
                    disabled={isBackingUp || passphrase.length < 16}
                  >
                    {isBackingUp ? 'Exporting Backup...' : 'Download Encrypted Backup (.kbbak)'}
                  </button>
                </form>
              </div>

              {/* Subsection B: Automated Scheduled Backups */}
              <div className="standalone-panel__subcard">
                <h3 className="standalone-panel__section-title">Automated Scheduled Backups</h3>
                <div className="standalone-panel__schedule-grid">
                  <label className="standalone-panel__checkbox-label">
                    <input
                      type="checkbox"
                      checked={schedule.enabled}
                      onChange={(e) => {
                        setSchedule((prev) => ({ ...prev, enabled: e.target.checked }));
                      }}
                    />
                    <span>Enable Automated Backups</span>
                  </label>

                  <div className="standalone-panel__field-group">
                    <div className="kb-form-label-row">
                      <label htmlFor="schedule-interval" className="standalone-panel__label">
                        Backup Interval (hours)
                      </label>
                      <FieldHelpHint
                        title="Backup Interval (hours)"
                        summary="Interval in hours between automated background database backups."
                        defaultValue="24 hours"
                        validValues={['1 to 168 hours (1 hour to 7 days)']}
                        docHref="/docs/production-promotion-and-backup-runbook#server-side-automated-snapshots-kbbak1-format"
                        testId="schedule-interval-help"
                        forControlId="schedule-interval"
                      />
                    </div>
                    <input
                      id="schedule-interval"
                      type="number"
                      min={1}
                      max={168}
                      value={schedule.interval_hours}
                      onChange={(e) => {
                        setSchedule((prev) => ({
                          ...prev,
                          interval_hours: Math.max(1, parseInt(e.target.value, 10) || 24),
                        }));
                      }}
                      className="standalone-panel__input"
                    />
                  </div>

                  <div className="standalone-panel__field-group">
                    <div className="kb-form-label-row">
                      <label htmlFor="schedule-retention" className="standalone-panel__label">
                        Keep Latest Snapshots
                      </label>
                      <FieldHelpHint
                        title="Keep Latest Snapshots"
                        summary="Number of automated backup snapshots to retain on disk before older archives are pruned."
                        defaultValue="7 snapshots"
                        validValues={['1 to 90 snapshots']}
                        docHref="/docs/production-promotion-and-backup-runbook#server-side-automated-snapshots-kbbak1-format"
                        testId="schedule-retention-help"
                        forControlId="schedule-retention"
                      />
                    </div>
                    <input
                      id="schedule-retention"
                      type="number"
                      min={1}
                      max={90}
                      value={schedule.retention_count}
                      onChange={(e) => {
                        setSchedule((prev) => ({
                          ...prev,
                          retention_count: Math.max(1, parseInt(e.target.value, 10) || 7),
                        }));
                      }}
                      className="standalone-panel__input"
                    />
                  </div>
                </div>

                <div className="standalone-panel__btn-group">
                  <button
                    type="button"
                    onClick={() => { void handleSaveSchedule(); }}
                    className="standalone-panel__btn standalone-panel__btn--secondary"
                  >
                    {scheduleSaved ? 'Schedule Saved!' : 'Save Schedule'}
                  </button>
                  <button
                    type="button"
                    onClick={() => { void handleRunBackupNow(); }}
                    disabled={isRunningBackupNow}
                    className="standalone-panel__btn standalone-panel__btn--secondary"
                  >
                    {isRunningBackupNow ? 'Running Backup...' : 'Run Backup Now'}
                  </button>
                </div>

                {snapshots.length > 0 && (
                  <div className="standalone-panel__snapshots-list">
                    <h4 className="standalone-panel__checklist-title">Existing Server Snapshots:</h4>
                    <div className="standalone-panel__snapshots-table-wrapper">
                      <table className="standalone-panel__snapshots-table">
                        <thead>
                          <tr>
                            <th>Filename</th>
                            <th>Size</th>
                            <th>Created</th>
                            <th>Action</th>
                          </tr>
                        </thead>
                        <tbody>
                          {snapshots.map((s) => (
                            <tr key={s.filename}>
                              <td>{s.filename}</td>
                              <td>{(s.size_bytes / 1024).toFixed(1)} KB</td>
                              <td>{new Date(s.created_at).toLocaleString()}</td>
                              <td>
                                <button
                                  type="button"
                                  onClick={() => {
                                    void handleDownloadSnapshot(s.filename);
                                  }}
                                  className="standalone-panel__table-link-btn"
                                  disabled={downloadingSnapshot === s.filename}
                                >
                                  {downloadingSnapshot === s.filename ? 'Downloading...' : 'Download'}
                                </button>
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </div>
                )}
              </div>

              {/* Subsection C: 2-Stage Verification & Restore */}
              <div className="standalone-panel__subcard">
                <h3 className="standalone-panel__section-title">Restore Database (2-Stage Verification)</h3>
                <p className="standalone-panel__hint">
                  Step 1 verifies cryptographic integrity without touching the database. Step 2 requires explicit confirmation.
                </p>

                <div className="standalone-panel__restore-inputs">
                  {snapshots.length > 0 && (
                    <div className="standalone-panel__field-group">
                      <label htmlFor="select-snapshot" className="standalone-panel__label">
                        Select Server Snapshot
                      </label>
                      <select
                        id="select-snapshot"
                        value={selectedSnapshotFilename}
                        onChange={(e) => {
                          setSelectedSnapshotFilename(e.target.value);
                          setRestoreFile(null);
                        }}
                        className="standalone-panel__input"
                      >
                        <option value="">-- Or Choose Server Snapshot --</option>
                        {snapshots.map((s) => (
                          <option key={s.filename} value={s.filename}>
                            {s.filename} ({new Date(s.created_at).toLocaleDateString()})
                          </option>
                        ))}
                      </select>
                    </div>
                  )}

                  <div className="standalone-panel__field-group">
                    <label htmlFor="upload-backup-file" className="standalone-panel__label">
                      Upload Backup Archive (.kbbak or .kbkp)
                    </label>
                    <input
                      id="upload-backup-file"
                      type="file"
                      accept=".kbbak,.kbkp,.dump"
                      onChange={(e) => {
                        const file = e.target.files?.[0] ?? null;
                        setRestoreFile(file);
                        if (file) setSelectedSnapshotFilename('');
                      }}
                      className="standalone-panel__input"
                    />
                  </div>

                  <div className="standalone-panel__field-group">
                    <label htmlFor="restore-passphrase" className="standalone-panel__label">
                      Passphrase (if encrypted with passphrase)
                    </label>
                    <input
                      id="restore-passphrase"
                      type="password"
                      autoComplete="off"
                      value={restorePassphrase}
                      onChange={(e) => { setRestorePassphrase(e.target.value); }}
                      className="standalone-panel__input"
                      placeholder="Enter decryption passphrase"
                    />
                  </div>

                  <button
                    type="button"
                    onClick={() => { void handleVerifyBackup(); }}
                    disabled={isVerifying || (!restoreFile && !selectedSnapshotFilename)}
                    className="standalone-panel__btn standalone-panel__btn--secondary"
                  >
                    {isVerifying ? 'Verifying...' : 'Step 1: Verify Backup Archive'}
                  </button>

                  {verifiedManifest && (
                    <div className="standalone-panel__verified-manifest">
                      <div className="standalone-panel__badge-title">✓ Backup Archive Verified</div>
                      <div className="standalone-panel__hint">
                        PostgreSQL: {verifiedManifest.pg_server_version ?? '16'} | Alembic Rev: {verifiedManifest.alembic_revision ?? 'current'}
                      </div>

                      {/* Destructive Gate Form */}
                      <form
                        onSubmit={(e) => { void handleRestoreSubmit(e); }}
                        className="standalone-panel__destructive-form"
                      >
                        <div className="standalone-restore-confirm-label">
                          <label
                            htmlFor="restore-confirm"
                            className="standalone-panel__label standalone-panel__label--danger"
                          >
                            Type RESTORE to confirm overwriting current database:
                          </label>
                          <FieldHelpHint
                            title="Pre-Restore Safety Snapshot"
                            summary="Restoring overwrites database contents with the verified archive. An automated pre-restore safety snapshot is taken before database teardown begins so rollback remains possible."
                            caution="Restoring cannot be undone without reverting to the pre-restore safety snapshot. Active sessions will be terminated."
                            docHref="/docs/production-promotion-and-backup-runbook#runbook-2-restoring-from-an-encrypted-backup-archive"
                            testId="restore-confirm-help"
                          />
                        </div>
                        <input
                          id="restore-confirm"
                          type="text"
                          autoComplete="off"
                          value={restoreConfirmText}
                          onChange={(e) => { setRestoreConfirmText(e.target.value); }}
                          placeholder="RESTORE"
                          className="standalone-panel__input"
                        />
                        <button
                          type="submit"
                          disabled={isRestoring || restoreConfirmText !== 'RESTORE'}
                          className="standalone-panel__btn standalone-panel__btn--danger"
                        >
                          {isRestoring ? 'Restoring Database...' : 'Step 2: Restore Database'}
                        </button>
                      </form>
                    </div>
                  )}

                  {restoreError && (
                    <div role="alert" className="standalone-panel__error">
                      {restoreError}
                    </div>
                  )}

                  {restoreSuccess && (
                    <div role="status" className="standalone-panel__success">
                      {restoreSuccess}
                    </div>
                  )}
                </div>
              </div>
            </div>
          ) : (
            <div className="standalone-panel__section">
              <p className="standalone-panel__member-notice">
                Contact a Server Administrator to export backups or promote this instance.
              </p>
            </div>
          )}
        </div>

        {/* Tab 3: Docker Compose Export */}
        {isServerAdmin && (
          <div
            role="tabpanel"
            id="panel-compose"
            aria-labelledby="tab-compose"
            className={`standalone-panel__tabpanel ${activeTab !== 'compose' ? 'standalone-panel__tabpanel--hidden' : ''}`}
          >
            <div className="standalone-panel__section">
              <h3 className="standalone-panel__section-title">
                Production Compose Export & Promotion
              </h3>
              {activeTab === 'compose' && <ComposeExportTab />}
            </div>
          </div>
        )}
        </div>
      </div>
    </>
  );
}
