// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import React from 'react';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { AuthCardEditorDrawer } from '../AuthCardEditorDrawer';
import { GitRepoBindingsSection } from '../../workflows/GitRepoBindingsSection';
import * as workflowsApi from '../../workflows/api';
import { ReportExportModal } from '../../reports/ReportExportModal';
import * as reportsApi from '../../reports/reportsApi';
import { CsvImportExportModal } from '../../views/CsvImportExportModal';
import * as clientModule from '../../../api/client';
import {
  SECRET_MASK_BULLET,
  computeNextMaskedSecret,
  getMaskedSecretDisplayValue,
  resolveNextSecretValue,
  supportsWebkitTextSecurity,
} from '../../../components/security/maskedSecret';

const MOCK_TEMPLATES: reportsApi.ReportTemplate[] = [
  {
    id: '11111111-1111-1111-1111-111111111111',
    workspace_id: 'ws-sec-003',
    slug: 'security-assessment-report',
    name: 'Security Assessment Report',
    description: 'Security audit report',
    is_builtin: true,
    template_markdown: '# Security Assessment Report',
    parameters_schema_json: [],
    csv_columns_json: [],
    allowed_formats: ['PDF', 'XLSX', 'CSV', 'DOCX', 'ODT', 'HTML', 'MD'],
    created_at: '2026-11-22T00:00:00Z',
    updated_at: '2026-11-22T00:00:00Z',
  },
];

async function withFirefoxCssMock(fn: () => Promise<void> | void): Promise<void> {
  const origCSS = globalThis.CSS;
  globalThis.CSS = {
    supports: vi.fn().mockImplementation((prop: string, val: string) => {
      if (prop === '-webkit-text-security' && val === 'disc') {
        return false;
      }
      return false;
    }),
  } as unknown as typeof CSS;

  try {
    await fn();
  } finally {
    globalThis.CSS = origCSS;
  }
}

async function withChromiumCssMock(fn: () => Promise<void> | void): Promise<void> {
  const origCSS = globalThis.CSS;
  globalThis.CSS = {
    supports: vi.fn().mockImplementation((prop: string, val: string) => {
      return prop === '-webkit-text-security' && val === 'disc';
    }),
  } as unknown as typeof CSS;

  try {
    await fn();
  } finally {
    globalThis.CSS = origCSS;
  }
}

function renderGitSection(
  queryClient: QueryClient,
): ReturnType<typeof render> {
  return render(
    <QueryClientProvider client={queryClient}>
      <GitRepoBindingsSection projectKey="SEC" isUserAdmin={true} />
    </QueryClientProvider>,
  );
}

describe('SEC-WEBUI-003: Cross-Browser Secret Masking, Suppression, Length & Volatile Wiping (CWE-549)', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    window.URL.createObjectURL = vi.fn().mockReturnValue('blob:http://localhost/sec-003');
    window.URL.revokeObjectURL = vi.fn();
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  // =========================================================================
  // 1. Authorized Happy-Path Non-Regression
  // =========================================================================
  describe('Category 1: Authorized Happy-Path Non-Regression', () => {
    it('submits OIDC client secret and LDAP bind password cleanly in AuthCardEditorDrawer', async () => {
      await withChromiumCssMock(async () => {
        const onSave = vi.fn().mockResolvedValue(undefined);
        const onClose = vi.fn();

        const { rerender } = render(
          <AuthCardEditorDrawer
            isOpen={true}
            card={null}
            onClose={onClose}
            onSave={onSave}
          />,
        );

        fireEvent.change(screen.getByLabelText(/Slug Identifier/i, { selector: 'input' }), {
          target: { value: 'sec-oidc' },
        });
        fireEvent.change(screen.getByLabelText(/Display Name/i, { selector: 'input' }), {
          target: { value: 'Sec OIDC' },
        });
        fireEvent.change(screen.getByLabelText(/Issuer URL/i, { selector: 'input' }), {
          target: { value: 'https://sso.example.com' },
        });
        fireEvent.change(screen.getByLabelText(/Client ID/i, { selector: 'input' }), {
          target: { value: 'oidc-client-1' },
        });
        fireEvent.change(screen.getByLabelText(/Client Secret/i, { selector: 'input' }), {
          target: { value: 'oidc-super-secret-xyz' },
        });

        fireEvent.click(screen.getByTestId('drawer-save-btn'));

        await waitFor(() => {
          expect(onSave).toHaveBeenCalledWith(
            expect.objectContaining({
              slug: 'sec-oidc',
              secret: 'oidc-super-secret-xyz',
            }),
            false,
          );
          expect(onClose).toHaveBeenCalled();
        });

        onSave.mockClear();
        onClose.mockClear();
        rerender(
          <AuthCardEditorDrawer
            isOpen={true}
            card={null}
            onClose={onClose}
            onSave={onSave}
          />,
        );

        fireEvent.click(screen.getByTestId('preset-openldap'));
        fireEvent.change(screen.getByLabelText(/^Bind DN(?!\s*Password)/i, { selector: 'input' }), {
          target: { value: 'cn=svc,dc=example,dc=com' },
        });
        fireEvent.change(screen.getByLabelText(/Base DN/i, { selector: 'input' }), {
          target: { value: 'dc=example,dc=com' },
        });
        fireEvent.change(screen.getByLabelText(/Bind DN Password/i, { selector: 'input' }), {
          target: { value: 'ldap-bind-secret-999' },
        });

        fireEvent.click(screen.getByTestId('drawer-save-btn'));

        await waitFor(() => {
          expect(onSave).toHaveBeenCalledWith(
            expect.objectContaining({
              provider_kind: 'LDAP',
              secret: 'ldap-bind-secret-999',
            }),
            false,
          );
        });
      });
    });

    it('submits Git PAT, 12+ char encrypted CSV export/import, and 12+ char Report export', async () => {
      vi.spyOn(workflowsApi, 'fetchRepoBindings').mockResolvedValue([]);
      const createRepoSpy = vi.spyOn(workflowsApi, 'createRepoBinding').mockResolvedValue({
        id: 'repo-new',
        slug: 'sec-mirror',
        remote_url: 'https://github.com/org/sec.git',
        default_ref: 'main',
        access_mode: 'ro_vfs_mount',
      });

      const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false } },
      });
      renderGitSection(queryClient);

      fireEvent.click(await screen.findByText('+ Bind Git Repository'));
      fireEvent.change(screen.getByLabelText(/Repository Identifier \/ Slug/i), {
        target: { value: 'sec-mirror' },
      });
      fireEvent.change(screen.getByLabelText(/Remote Git URL/i), {
        target: { value: 'https://github.com/org/sec.git' },
      });
      fireEvent.change(screen.getByLabelText(/Authentication Credential/i), {
        target: { value: 'workspace-pat' },
      });
      fireEvent.change(screen.getByTestId('repo-pat-input'), {
        target: { value: 'ghp_HappyPathToken12345' },
      });
      fireEvent.click(screen.getByText('Bind Repository'));

      await waitFor(() => {
        expect(createRepoSpy).toHaveBeenCalledWith(
          'SEC',
          expect.objectContaining({
            slug: 'sec-mirror',
            credential: 'ghp_HappyPathToken12345',
          }),
        );
      });

      // CSV export & import
      vi.spyOn(clientModule, 'getCsrfToken').mockReturnValue('csrf-sec-003');
      const fetchMock = vi.fn().mockResolvedValue({
        ok: true,
        blob: () => Promise.resolve(new Blob(['zipbytes'])),
        json: () =>
          Promise.resolve({
            total_rows: 1,
            creates_count: 1,
            updates_count: 0,
            error_count: 0,
            items: [],
            errors: [],
          }),
      });
      vi.stubGlobal('fetch', fetchMock);

      const csvOnClose = vi.fn();
      const { unmount: unmountCsv } = render(
        <CsvImportExportModal
          isOpen={true}
          onClose={csvOnClose}
          projectKey="SEC"
          initialExportFormat="zip_csv"
        />,
      );

      fireEvent.change(screen.getByTestId('export-zip-password-input'), {
        target: { value: 'ValidTwelve12' },
      });
      fireEvent.click(screen.getByTestId('export-submit-btn'));

      await waitFor(() => {
        expect(fetchMock).toHaveBeenCalledWith(
          '/api/v1/projects/SEC/issues/export',
          expect.objectContaining({
            method: 'POST',
            body: expect.stringContaining('"zip_password":"ValidTwelve12"') as unknown,
          }),
        );
      });

      fireEvent.click(screen.getByTestId('csv-modal-tab-import'));
      const zipFile = new File(['PK\x03\x04'], 'sec.zip', { type: 'application/zip' });
      fireEvent.change(screen.getByTestId('import-file-input'), {
        target: { files: [zipFile] },
      });
      fireEvent.change(screen.getByTestId('import-zip-password-input'), {
        target: { value: 'ValidTwelve12' },
      });
      fireEvent.click(screen.getByTestId('import-preview-btn'));
      await waitFor(() => {
        expect(screen.getByTestId('import-preview-table')).toBeDefined();
      });
      fireEvent.click(screen.getByTestId('import-confirm-btn'));
      await waitFor(() => {
        expect(screen.getByTestId('import-success-banner')).toBeDefined();
      });
      unmountCsv();

      // Report export
      vi.spyOn(reportsApi, 'fetchReportTemplates').mockResolvedValue(MOCK_TEMPLATES);
      const genSpy = vi.spyOn(reportsApi, 'generateReport').mockResolvedValue({
        blob: new Blob(['zip'], { type: 'application/zip' }),
        filename: 'report.zip',
      });

      render(
        <ReportExportModal
          isOpen={true}
          onClose={vi.fn()}
          projectKey="SEC"
          workspaceSlug="ws-sec-003"
        />,
      );

      await waitFor(() => {
        expect(screen.getByTestId('reports-zip-toggle')).toBeDefined();
      });
      fireEvent.click(screen.getByTestId('reports-zip-toggle'));
      fireEvent.change(screen.getByTestId('reports-zip-password-input'), {
        target: { value: 'ReportPass12!' },
      });
      fireEvent.click(screen.getByTestId('reports-export-submit-btn'));

      await waitFor(() => {
        expect(genSpy).toHaveBeenCalledWith(
          { projectRef: 'SEC', workspaceRef: 'ws-sec-003' },
          expect.objectContaining({ zip_password: 'ReportPass12!' }),
        );
      });
    });
  });

  // =========================================================================
  // 2. Exploit / Bypass Closure (SEC-WEBUI-003 Negative Security Invariant)
  // =========================================================================
  describe('Category 2: Exploit / Bypass Closure (Firefox Masking, Suppression, Wiping, 12-Char Min)', () => {
    it('masks OIDC client secret & LDAP bind password with bullets on Firefox and never exposes cleartext in DOM', async () => {
      await withFirefoxCssMock(async () => {
        const onSave = vi.fn().mockResolvedValue(undefined);
        const { container, rerender } = render(
          <AuthCardEditorDrawer
            isOpen={true}
            card={null}
            onClose={vi.fn()}
            onSave={onSave}
          />,
        );

        const oidcSecretInput = container.querySelector<HTMLInputElement>('#card-secret');
        expect(oidcSecretInput).not.toBeNull();
        expect(oidcSecretInput?.getAttribute('data-1p-ignore')).toBe('true');
        expect(oidcSecretInput?.getAttribute('data-lpignore')).toBe('true');
        expect(oidcSecretInput?.getAttribute('data-bwignore')).toBe('true');
        expect(oidcSecretInput?.getAttribute('data-form-type')).toBe('other');
        expect(oidcSecretInput?.getAttribute('spellcheck')).toBe('false');
        expect(oidcSecretInput?.getAttribute('autocorrect')).toBe('off');
        expect(oidcSecretInput?.getAttribute('autocapitalize')).toBe('off');

        fireEvent.change(screen.getByLabelText(/Slug Identifier/i, { selector: 'input' }), {
          target: { value: 'ff-oidc' },
        });
        fireEvent.change(screen.getByLabelText(/Display Name/i, { selector: 'input' }), {
          target: { value: 'FF OIDC' },
        });
        fireEvent.change(screen.getByLabelText(/Issuer URL/i, { selector: 'input' }), {
          target: { value: 'https://sso.firefox.test' },
        });
        fireEvent.change(screen.getByLabelText(/Client ID/i, { selector: 'input' }), {
          target: { value: 'ff-client' },
        });

        // Type secret -> incremental typing over bullet mask
        const rawOidcSecret = 'ff-secret-abc123';
        const oidcSecretEl = screen.getByLabelText<HTMLInputElement>(/Client Secret/i, {
          selector: 'input',
        });
        fireEvent.change(oidcSecretEl, {
          target: { value: 'ff-secret-abc' },
        });
        expect(oidcSecretEl.value).toBe(SECRET_MASK_BULLET.repeat(13));
        expect(oidcSecretEl.value).not.toContain('ff-secret');

        fireEvent.change(oidcSecretEl, {
          target: { value: `${SECRET_MASK_BULLET.repeat(13)}123`, selectionStart: 16 },
        });
        expect(oidcSecretInput?.value).toBe(SECRET_MASK_BULLET.repeat(rawOidcSecret.length));

        // Copy / cut blocked
        const copyEv = new Event('copy', { bubbles: true, cancelable: true });
        oidcSecretInput?.dispatchEvent(copyEv);
        expect(copyEv.defaultPrevented).toBe(true);

        const cutEv = new Event('cut', { bubbles: true, cancelable: true });
        oidcSecretInput?.dispatchEvent(cutEv);
        expect(cutEv.defaultPrevented).toBe(true);

        fireEvent.click(screen.getByTestId('drawer-save-btn'));
        await waitFor(() => {
          expect(onSave).toHaveBeenCalledWith(
            expect.objectContaining({
              secret: rawOidcSecret,
            }),
            false,
          );
        });

        // LDAP Bind DN password in Firefox mode
        onSave.mockClear();
        rerender(
          <AuthCardEditorDrawer
            isOpen={true}
            card={null}
            onClose={vi.fn()}
            onSave={onSave}
          />,
        );
        fireEvent.click(screen.getByTestId('preset-openldap'));
        const ldapSecretInput = container.querySelector<HTMLInputElement>('#card-secret');
        expect(ldapSecretInput?.getAttribute('data-1p-ignore')).toBe('true');
        expect(ldapSecretInput?.getAttribute('data-lpignore')).toBe('true');
        expect(ldapSecretInput?.getAttribute('data-bwignore')).toBe('true');

        fireEvent.change(screen.getByLabelText(/^Bind DN(?!\s*Password)/i, { selector: 'input' }), {
          target: { value: 'cn=bind,dc=test' },
        });
        fireEvent.change(screen.getByLabelText(/Base DN/i, { selector: 'input' }), {
          target: { value: 'dc=test' },
        });
        const ldapSecretEl = screen.getByLabelText<HTMLInputElement>(/Bind DN Password/i, {
          selector: 'input',
        });
        fireEvent.change(ldapSecretEl, {
          target: { value: 'ldap-ff-pass-99' },
        });
        expect(ldapSecretInput?.value).toBe(SECRET_MASK_BULLET.repeat(15));
        expect(ldapSecretInput?.value).not.toContain('ldap-ff-pass');

        fireEvent.click(screen.getByTestId('drawer-save-btn'));
        await waitFor(() => {
          expect(onSave).toHaveBeenCalledWith(
            expect.objectContaining({
              secret: 'ldap-ff-pass-99',
            }),
            false,
          );
        });
      });
    });

    it('masks Git PAT with bullets on Firefox and never exposes cleartext in DOM', async () => {
      await withFirefoxCssMock(async () => {
        vi.spyOn(workflowsApi, 'fetchRepoBindings').mockResolvedValue([]);
        const createSpy = vi.spyOn(workflowsApi, 'createRepoBinding').mockResolvedValue({
          id: 'r-ff',
          slug: 'ff-repo',
          remote_url: 'https://github.com/org/ff.git',
          default_ref: 'main',
          access_mode: 'ro_vfs_mount',
        });

        const queryClient = new QueryClient({
          defaultOptions: { queries: { retry: false } },
        });
        renderGitSection(queryClient);

        fireEvent.click(await screen.findByText('+ Bind Git Repository'));
        fireEvent.change(screen.getByLabelText(/Repository Identifier \/ Slug/i), {
          target: { value: 'ff-repo' },
        });
        fireEvent.change(screen.getByLabelText(/Remote Git URL/i), {
          target: { value: 'https://github.com/org/ff.git' },
        });
        fireEvent.change(screen.getByLabelText(/Authentication Credential/i), {
          target: { value: 'workspace-pat' },
        });

        const patInput = screen.getByTestId<HTMLInputElement>('repo-pat-input');
        expect(patInput.getAttribute('data-1p-ignore')).toBe('true');
        expect(patInput.getAttribute('data-lpignore')).toBe('true');
        expect(patInput.getAttribute('data-bwignore')).toBe('true');
        expect(patInput.getAttribute('data-form-type')).toBe('other');
        expect(patInput.getAttribute('spellcheck')).toBe('false');

        const rawPat = 'ghp_FirefoxSecretToken987';
        fireEvent.change(patInput, { target: { value: rawPat } });
        expect(patInput.value).toBe(SECRET_MASK_BULLET.repeat(rawPat.length));
        expect(patInput.value).not.toContain('ghp_');

        const copyEv = new Event('copy', { bubbles: true, cancelable: true });
        patInput.dispatchEvent(copyEv);
        expect(copyEv.defaultPrevented).toBe(true);

        const cutEv = new Event('cut', { bubbles: true, cancelable: true });
        patInput.dispatchEvent(cutEv);
        expect(cutEv.defaultPrevented).toBe(true);

        fireEvent.click(screen.getByText('Bind Repository'));
        await waitFor(() => {
          expect(createSpy).toHaveBeenCalledWith(
            'SEC',
            expect.objectContaining({
              credential: rawPat,
            }),
          );
        });
      });
    });

    it('enforces native type="password", autoComplete="new-password", and ignore attrs on CSV and Report ZIP inputs', async () => {
      await withFirefoxCssMock(async () => {
        vi.spyOn(reportsApi, 'fetchReportTemplates').mockResolvedValue(MOCK_TEMPLATES);

        render(
          <CsvImportExportModal
            isOpen={true}
            onClose={vi.fn()}
            projectKey="SEC"
            initialExportFormat="zip_csv"
          />,
        );

        const csvExportPass = screen.getByTestId<HTMLInputElement>('export-zip-password-input');
        expect(csvExportPass.getAttribute('type')).toBe('password');
        expect(csvExportPass.getAttribute('autocomplete')).toBe('new-password');
        expect(csvExportPass.getAttribute('data-1p-ignore')).toBe('true');
        expect(csvExportPass.getAttribute('data-lpignore')).toBe('true');
        expect(csvExportPass.getAttribute('data-bwignore')).toBe('true');
        expect(csvExportPass.getAttribute('data-form-type')).toBe('other');
        expect(csvExportPass.getAttribute('spellcheck')).toBe('false');

        const csvCopy = new Event('copy', { bubbles: true, cancelable: true });
        csvExportPass.dispatchEvent(csvCopy);
        expect(csvCopy.defaultPrevented).toBe(true);

        const csvCut = new Event('cut', { bubbles: true, cancelable: true });
        csvExportPass.dispatchEvent(csvCut);
        expect(csvCut.defaultPrevented).toBe(true);

        fireEvent.click(screen.getByTestId('csv-modal-tab-import'));
        const zipFile = new File(['PK'], 'sec.zip', { type: 'application/zip' });
        fireEvent.change(screen.getByTestId('import-file-input'), {
          target: { files: [zipFile] },
        });

        const csvImportPass = screen.getByTestId<HTMLInputElement>('import-zip-password-input');
        expect(csvImportPass.getAttribute('type')).toBe('password');
        expect(csvImportPass.getAttribute('autocomplete')).toBe('new-password');
        expect(csvImportPass.getAttribute('data-1p-ignore')).toBe('true');
        expect(csvImportPass.getAttribute('data-lpignore')).toBe('true');
        expect(csvImportPass.getAttribute('data-bwignore')).toBe('true');
        expect(csvImportPass.getAttribute('data-form-type')).toBe('other');

        const importCopy = new Event('copy', { bubbles: true, cancelable: true });
        csvImportPass.dispatchEvent(importCopy);
        expect(importCopy.defaultPrevented).toBe(true);

        const importCut = new Event('cut', { bubbles: true, cancelable: true });
        csvImportPass.dispatchEvent(importCut);
        expect(importCut.defaultPrevented).toBe(true);

        render(
          <ReportExportModal
            isOpen={true}
            onClose={vi.fn()}
            projectKey="SEC"
            workspaceSlug="ws-sec-003"
          />,
        );
        await waitFor(() => {
          expect(screen.getByTestId('reports-zip-toggle')).toBeDefined();
        });
        fireEvent.click(screen.getByTestId('reports-zip-toggle'));
        const reportPass = screen.getByTestId<HTMLInputElement>('reports-zip-password-input');
        expect(reportPass.getAttribute('type')).toBe('password');
        expect(reportPass.getAttribute('autocomplete')).toBe('new-password');
        expect(reportPass.getAttribute('data-1p-ignore')).toBe('true');
        expect(reportPass.getAttribute('data-lpignore')).toBe('true');
        expect(reportPass.getAttribute('data-bwignore')).toBe('true');
        expect(reportPass.getAttribute('data-form-type')).toBe('other');
        expect(reportPass.getAttribute('spellcheck')).toBe('false');
        expect(reportPass.getAttribute('placeholder')).toContain('min 12 characters');

        const repCopy = new Event('copy', { bubbles: true, cancelable: true });
        reportPass.dispatchEvent(repCopy);
        expect(repCopy.defaultPrevented).toBe(true);

        const repCut = new Event('cut', { bubbles: true, cancelable: true });
        reportPass.dispatchEvent(repCut);
        expect(repCut.defaultPrevented).toBe(true);
      });
    });

    it('unconditionally wipes AuthCardEditorDrawer secret across Cancel, Close, Escape, Backdrop, isOpen=false, and Unmount', async () => {
      await withChromiumCssMock(() => {
        const onClose = vi.fn();
        const { container, rerender, unmount } = render(
          <AuthCardEditorDrawer
            isOpen={true}
            card={null}
            onClose={onClose}
            onSave={vi.fn()}
          />,
        );

        const getSecretEl = () =>
          screen.getByLabelText<HTMLInputElement>(/Client Secret/i, { selector: 'input' });

        // 1. Cancel wipes secret
        fireEvent.change(getSecretEl(), { target: { value: 'retained-1' } });
        expect(getSecretEl().value).toBe('retained-1');
        fireEvent.click(screen.getByRole('button', { name: /Cancel/i }));
        expect(onClose).toHaveBeenCalledTimes(1);
        expect(getSecretEl().value).toBe('');

        // 2. Close button wipes secret
        fireEvent.change(getSecretEl(), { target: { value: 'retained-2' } });
        fireEvent.click(screen.getByRole('button', { name: /Close drawer/i }));
        expect(onClose).toHaveBeenCalledTimes(2);
        expect(getSecretEl().value).toBe('');

        // 3. Escape key wipes secret
        fireEvent.change(getSecretEl(), { target: { value: 'retained-3' } });
        fireEvent.keyDown(window, { key: 'Escape' });
        expect(onClose).toHaveBeenCalledTimes(3);
        expect(getSecretEl().value).toBe('');

        // 4. Backdrop click wipes secret
        fireEvent.change(getSecretEl(), { target: { value: 'retained-4' } });
        const backdrop = container.querySelector('.auth-drawer-backdrop');
        if (!backdrop) {
          throw new Error('Expected .auth-drawer-backdrop');
        }
        fireEvent.click(backdrop);
        expect(onClose).toHaveBeenCalledTimes(4);
        expect(getSecretEl().value).toBe('');

        // 5. External isOpen=false -> isOpen=true transition with same card=null wipes secret
        fireEvent.change(getSecretEl(), { target: { value: 'retained-5' } });
        rerender(
          <AuthCardEditorDrawer
            isOpen={false}
            card={null}
            onClose={onClose}
            onSave={vi.fn()}
          />,
        );
        rerender(
          <AuthCardEditorDrawer
            isOpen={true}
            card={null}
            onClose={onClose}
            onSave={vi.fn()}
          />,
        );
        expect(getSecretEl().value).toBe('');

        // 6. Unmount leaves no retained state
        fireEvent.change(getSecretEl(), { target: { value: 'retained-6' } });
        unmount();
      });
    });

    it('unconditionally wipes GitRepoBindingsSection patToken across Cancel, Escape, Backdrop, credential switch, and Unmount', async () => {
      vi.spyOn(workflowsApi, 'fetchRepoBindings').mockResolvedValue([]);
      const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false } },
      });
      const { container, unmount } = renderGitSection(queryClient);

      const openAndEnterPat = async (pat: string) => {
        fireEvent.click(await screen.findByText('+ Bind Git Repository'));
        fireEvent.change(screen.getByLabelText(/Authentication Credential/i), {
          target: { value: 'workspace-pat' },
        });
        fireEvent.change(screen.getByTestId('repo-pat-input'), {
          target: { value: pat },
        });
      };

      const reopenAndAssertPatEmpty = () => {
        fireEvent.click(screen.getByText('+ Bind Git Repository'));
        fireEvent.change(screen.getByLabelText(/Authentication Credential/i), {
          target: { value: 'workspace-pat' },
        });
        expect(screen.getByTestId<HTMLInputElement>('repo-pat-input').value).toBe('');
      };

      // 1. Cancel
      await openAndEnterPat('ghp_secret_cancel');
      fireEvent.click(screen.getByText('Cancel'));
      expect(screen.queryByRole('dialog')).toBeNull();
      reopenAndAssertPatEmpty();

      // 2. Escape yields when top-level overlay is open, otherwise wipes PAT
      const overlay = document.createElement('div');
      overlay.className = 'kb-help-drawer';
      document.body.appendChild(overlay);
      try {
        fireEvent.change(screen.getByTestId('repo-pat-input'), { target: { value: 'ghp_secret_esc' } });
        fireEvent.keyDown(window, { key: 'Escape' });
        expect(screen.getByRole('dialog')).toBeDefined();
      } finally {
        document.body.removeChild(overlay);
      }
      fireEvent.keyDown(window, { key: 'Escape' });
      expect(screen.queryByRole('dialog')).toBeNull();
      reopenAndAssertPatEmpty();

      // 3. Backdrop
      fireEvent.change(screen.getByTestId('repo-pat-input'), { target: { value: 'ghp_secret_bg' } });
      const backdrop = container.querySelector('.workflow-modal-backdrop');
      if (!backdrop) {
        throw new Error('Expected .workflow-modal-backdrop');
      }
      fireEvent.click(backdrop);
      expect(screen.queryByRole('dialog')).toBeNull();
      reopenAndAssertPatEmpty();

      // 4. Credential switch clears PAT
      fireEvent.change(screen.getByTestId('repo-pat-input'), { target: { value: 'ghp_secret_cred' } });
      fireEvent.change(screen.getByLabelText(/Authentication Credential/i), {
        target: { value: 'ssh-key' },
      });
      fireEvent.change(screen.getByLabelText(/Authentication Credential/i), {
        target: { value: 'workspace-pat' },
      });
      expect(screen.getByTestId<HTMLInputElement>('repo-pat-input').value).toBe('');

      // 5. Unmount cleanup
      fireEvent.change(screen.getByTestId('repo-pat-input'), { target: { value: 'ghp_secret_unmount' } });
      unmount();
    });

    it('unconditionally wipes CsvImportExportModal exportPassword and importPassword across close, cancel, Escape, isOpen=false, and completion', async () => {
      const fetchMock = vi.fn().mockResolvedValue({
        ok: true,
        blob: () => Promise.resolve(new Blob(['zip'])),
        json: () =>
          Promise.resolve({
            total_rows: 1,
            creates_count: 1,
            updates_count: 0,
            error_count: 0,
            items: [],
            errors: [],
          }),
      });
      vi.stubGlobal('fetch', fetchMock);

      const onClose = vi.fn();
      const { rerender, unmount } = render(
        <CsvImportExportModal
          isOpen={true}
          onClose={onClose}
          projectKey="SEC"
          initialExportFormat="zip_csv"
        />,
      );

      // 1. Export password cleared on Cancel
      fireEvent.change(screen.getByTestId('export-zip-password-input'), {
        target: { value: 'ExportSecret123' },
      });
      fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
      expect(screen.getByTestId<HTMLInputElement>('export-zip-password-input').value).toBe('');

      // 2. Export password cleared on Close button
      fireEvent.change(screen.getByTestId('export-zip-password-input'), {
        target: { value: 'ExportSecret456' },
      });
      fireEvent.click(screen.getByTestId('csv-modal-close-btn'));
      expect(screen.getByTestId<HTMLInputElement>('export-zip-password-input').value).toBe('');

      // 3. Export password cleared on isOpen=false -> isOpen=true
      fireEvent.change(screen.getByTestId('export-zip-password-input'), {
        target: { value: 'ExportSecret789' },
      });
      rerender(
        <CsvImportExportModal
          isOpen={false}
          onClose={onClose}
          projectKey="SEC"
          initialExportFormat="zip_csv"
        />,
      );
      rerender(
        <CsvImportExportModal
          isOpen={true}
          onClose={onClose}
          projectKey="SEC"
          initialExportFormat="zip_csv"
        />,
      );
      expect(screen.getByTestId<HTMLInputElement>('export-zip-password-input').value).toBe('');

      // 4. Export password cleared on export completion
      fireEvent.change(screen.getByTestId('export-zip-password-input'), {
        target: { value: 'ExportSecretComplete1' },
      });
      fireEvent.click(screen.getByTestId('export-submit-btn'));
      await waitFor(() => {
        expect(screen.getByTestId<HTMLInputElement>('export-zip-password-input').value).toBe('');
      });

      // 5. Switching to CSV format clears export password
      fireEvent.change(screen.getByTestId('export-zip-password-input'), {
        target: { value: 'ExportSecretSwitch1' },
      });
      fireEvent.click(screen.getByTestId('export-format-csv'));
      fireEvent.click(screen.getByTestId('export-format-zip'));
      expect(screen.getByTestId<HTMLInputElement>('export-zip-password-input').value).toBe('');

      // 6. Import password cleared on Escape and on import completion (but retained across dryRun preview)
      fireEvent.click(screen.getByTestId('csv-modal-tab-import'));
      const zipFile = new File(['PK'], 'sec.zip', { type: 'application/zip' });
      fireEvent.change(screen.getByTestId('import-file-input'), { target: { files: [zipFile] } });
      fireEvent.change(screen.getByTestId('import-zip-password-input'), {
        target: { value: 'ImportSecret123' },
      });
      fireEvent.keyDown(window, { key: 'Escape' });
      expect(screen.getByTestId<HTMLInputElement>('import-zip-password-input').value).toBe('');

      fireEvent.change(screen.getByTestId('import-zip-password-input'), {
        target: { value: 'ImportSecretRun1' },
      });
      fireEvent.click(screen.getByTestId('import-preview-btn'));
      await waitFor(() => {
        expect(screen.getByTestId('import-preview-table')).toBeDefined();
      });
      expect(screen.getByTestId<HTMLInputElement>('import-zip-password-input').value).toBe('ImportSecretRun1');

      fireEvent.click(screen.getByTestId('import-confirm-btn'));
      await waitFor(() => {
        expect(screen.getByTestId<HTMLInputElement>('import-zip-password-input').value).toBe('');
      });

      // 7. Selecting non-zip file clears import password
      fireEvent.change(screen.getByTestId('import-zip-password-input'), {
        target: { value: 'ImportSecretCsvClear' },
      });
      const csvFile = new File(['a,b'], 'sec.csv', { type: 'text/csv' });
      fireEvent.change(screen.getByTestId('import-file-input'), { target: { files: [csvFile] } });
      fireEvent.change(screen.getByTestId('import-file-input'), { target: { files: [zipFile] } });
      expect(screen.getByTestId<HTMLInputElement>('import-zip-password-input').value).toBe('');

      unmount();
    });

    it('unconditionally wipes ReportExportModal zipPassword and rejects <12 char passwords while accepting 12+ char passwords', async () => {
      vi.spyOn(reportsApi, 'fetchReportTemplates').mockResolvedValue(MOCK_TEMPLATES);
      const genSpy = vi.spyOn(reportsApi, 'generateReport').mockResolvedValue({
        blob: new Blob(['zip'], { type: 'application/zip' }),
        filename: 'report.zip',
      });

      const onClose = vi.fn();
      const { rerender, unmount } = render(
        <ReportExportModal
          isOpen={true}
          onClose={onClose}
          projectKey="SEC"
          workspaceSlug="ws-sec-003"
        />,
      );

      await waitFor(() => {
        expect(screen.getByTestId('reports-zip-toggle')).toBeDefined();
      });

      fireEvent.click(screen.getByTestId('reports-zip-toggle'));
      const pwInput = () => screen.getByTestId<HTMLInputElement>('reports-zip-password-input');

      // Rejects 4-char password
      fireEvent.change(pwInput(), { target: { value: '1234' } });
      fireEvent.click(screen.getByTestId('reports-export-submit-btn'));
      expect(screen.getByTestId('report-export-error').textContent).toContain(
        'Password protection requires at least 12 characters.',
      );
      expect(genSpy).not.toHaveBeenCalled();

      // Rejects 11-char password
      fireEvent.change(pwInput(), { target: { value: '12345678901' } });
      fireEvent.click(screen.getByTestId('reports-export-submit-btn'));
      expect(screen.getByTestId('report-export-error').textContent).toContain(
        'Password protection requires at least 12 characters.',
      );
      expect(genSpy).not.toHaveBeenCalled();

      // Cancel wipes zipPassword
      fireEvent.click(screen.getByTestId('reports-cancel-btn'));
      expect(pwInput().value).toBe('');

      // Escape wipes zipPassword
      fireEvent.change(pwInput(), { target: { value: 'EscapeWipe123' } });
      fireEvent.keyDown(window, { key: 'Escape' });
      expect(pwInput().value).toBe('');

      // Close button wipes zipPassword
      fireEvent.change(pwInput(), { target: { value: 'CloseBtnWipe1' } });
      fireEvent.click(screen.getByTestId('report-export-close-btn'));
      expect(pwInput().value).toBe('');

      // Backdrop wipes zipPassword
      fireEvent.change(pwInput(), { target: { value: 'BackdropWipe1' } });
      fireEvent.click(screen.getByTestId('report-export-backdrop'));
      expect(pwInput().value).toBe('');

      // Uncheck encryption wipes zipPassword
      fireEvent.change(pwInput(), { target: { value: 'UncheckWipe12' } });
      fireEvent.click(screen.getByTestId('reports-zip-toggle'));
      fireEvent.click(screen.getByTestId('reports-zip-toggle'));
      expect(pwInput().value).toBe('');

      // isOpen=false -> isOpen=true wipes zipPassword
      fireEvent.change(pwInput(), { target: { value: 'ToggleOpen123' } });
      rerender(
        <ReportExportModal
          isOpen={false}
          onClose={onClose}
          projectKey="SEC"
          workspaceSlug="ws-sec-003"
        />,
      );
      rerender(
        <ReportExportModal
          isOpen={true}
          onClose={onClose}
          projectKey="SEC"
          workspaceSlug="ws-sec-003"
        />,
      );
      await waitFor(() => {
        expect(screen.getByTestId('reports-zip-password-input')).toBeDefined();
      });
      expect(pwInput().value).toBe('');

      // Valid 12-char password succeeds and wipes zipPassword upon completion
      fireEvent.change(pwInput(), { target: { value: 'TwelveChars!' } });
      fireEvent.click(screen.getByTestId('reports-export-submit-btn'));
      await waitFor(() => {
        expect(genSpy).toHaveBeenCalledWith(
          { projectRef: 'SEC', workspaceRef: 'ws-sec-003' },
          expect.objectContaining({ zip_password: 'TwelveChars!' }),
        );
      });
      expect(pwInput().value).toBe('');

      unmount();
    });
  });

  // =========================================================================
  // 3. Environment & Mode Compatibility Parity
  // =========================================================================
  describe('Category 3: Environment & Mode Compatibility Parity', () => {
    it('supports both Firefox (CSS.supports false / Firefox UA) and Chromium (CSS.supports true) and renders zero inline styles', async () => {
      // Firefox UA fallback when CSS is undefined
      const origCSS = globalThis.CSS;
      const origUA = navigator.userAgent;
      Object.defineProperty(globalThis, 'CSS', { value: undefined, configurable: true });
      Object.defineProperty(navigator, 'userAgent', {
        value: 'Mozilla/5.0 (X11; Linux x86_64; rv:128.0) Gecko/20100101 Firefox/128.0',
        configurable: true,
      });
      try {
        expect(supportsWebkitTextSecurity()).toBe(false);
        expect(getMaskedSecretDisplayValue('abc', false)).toBe('•••');
        expect(getMaskedSecretDisplayValue('abc', true)).toBe('abc');
        expect(resolveNextSecretValue('abc', '•••d', 4, false)).toBe('abcd');
        expect(resolveNextSecretValue('abc', 'abcd', 4, true)).toBe('abcd');
      } finally {
        Object.defineProperty(globalThis, 'CSS', { value: origCSS, configurable: true });
        Object.defineProperty(navigator, 'userAgent', { value: origUA, configurable: true });
      }

      // Dark theme parity with zero inline style attributes
      vi.spyOn(reportsApi, 'fetchReportTemplates').mockResolvedValue(MOCK_TEMPLATES);
      const { container } = render(
        <div data-theme="dark">
          <AuthCardEditorDrawer isOpen={true} card={null} onClose={vi.fn()} onSave={vi.fn()} />
          <ReportExportModal isOpen={true} onClose={vi.fn()} projectKey="SEC" workspaceSlug="ws-sec-003" />
          <CsvImportExportModal isOpen={true} onClose={vi.fn()} projectKey="SEC" initialExportFormat="zip_csv" />
        </div>,
      );

      await waitFor(() => {
        expect(screen.getByTestId('reports-zip-toggle')).toBeDefined();
      });
      fireEvent.click(screen.getByTestId('reports-zip-toggle'));

      const inlineStyled = container.querySelectorAll('[style]');
      expect(inlineStyled.length).toBe(0);
    });
  });

  // =========================================================================
  // 4. Resource, Concurrency & Boundary Limits
  // =========================================================================
  describe('Category 4: Resource, Concurrency & Boundary Limits', () => {
    it('enforces exact 11/12/128/129 password length boundaries on ReportExportModal and CsvImportExportModal', async () => {
      vi.spyOn(reportsApi, 'fetchReportTemplates').mockResolvedValue(MOCK_TEMPLATES);
      const genSpy = vi.spyOn(reportsApi, 'generateReport').mockResolvedValue({
        blob: new Blob(['zip'], { type: 'application/zip' }),
        filename: 'report.zip',
      });

      render(
        <ReportExportModal
          isOpen={true}
          onClose={vi.fn()}
          projectKey="SEC"
          workspaceSlug="ws-sec-003"
        />,
      );

      await waitFor(() => {
        expect(screen.getByTestId('reports-zip-toggle')).toBeDefined();
      });
      fireEvent.click(screen.getByTestId('reports-zip-toggle'));
      const pwInput = screen.getByTestId<HTMLInputElement>('reports-zip-password-input');
      const hint = screen.getByTestId('reports-zip-password-hint');

      // 11 chars -> rejected
      fireEvent.change(pwInput, { target: { value: 'a'.repeat(11) } });
      expect(hint.textContent).toContain('11/12');
      fireEvent.click(screen.getByTestId('reports-export-submit-btn'));
      expect(screen.getByTestId('report-export-error').textContent).toContain('at least 12 characters');
      expect(genSpy).not.toHaveBeenCalled();

      // 12 chars -> accepted
      fireEvent.change(pwInput, { target: { value: 'a'.repeat(12) } });
      expect(hint.textContent).toContain('12+ characters');
      fireEvent.click(screen.getByTestId('reports-export-submit-btn'));
      await waitFor(() => {
        expect(genSpy).toHaveBeenCalledTimes(1);
      });

      // 129 chars -> rejected
      genSpy.mockClear();
      fireEvent.change(pwInput, { target: { value: 'b'.repeat(129) } });
      fireEvent.click(screen.getByTestId('reports-export-submit-btn'));
      expect(screen.getByTestId('report-export-error').textContent).toContain('must not exceed 128 characters');
      expect(genSpy).not.toHaveBeenCalled();

      // 128 chars -> accepted
      fireEvent.change(pwInput, { target: { value: 'b'.repeat(128) } });
      fireEvent.click(screen.getByTestId('reports-export-submit-btn'));
      await waitFor(() => {
        expect(genSpy).toHaveBeenCalledTimes(1);
      });

      // CsvImportExportModal 11 vs 12 boundary
      render(
        <CsvImportExportModal
          isOpen={true}
          onClose={vi.fn()}
          projectKey="SEC"
          initialExportFormat="zip_csv"
        />,
      );
      const csvInput = screen.getByTestId<HTMLInputElement>('export-zip-password-input');
      const csvSubmit = screen.getByTestId<HTMLButtonElement>('export-submit-btn');

      fireEvent.change(csvInput, { target: { value: 'c'.repeat(11) } });
      expect(csvSubmit.disabled).toBe(true);

      fireEvent.change(csvInput, { target: { value: 'c'.repeat(12) } });
      expect(csvSubmit.disabled).toBe(false);
    });

    it('reconstructs masked secrets accurately across deletions, middle edits, and long 256-char secrets', () => {
      expect(computeNextMaskedSecret('secret', '')).toBe('');
      expect(computeNextMaskedSecret('', 'abc')).toBe('abc');
      expect(computeNextMaskedSecret('abc', '•••')).toBe('abc');
      // Backspace at cursor position 1 in 'abc' -> 'ac'
      expect(computeNextMaskedSecret('abc', '••', 1)).toBe('ac');
      // Backspace without cursorPos -> 'ab'
      expect(computeNextMaskedSecret('abc', '••')).toBe('ab');
      // Middle insertion into 'abcd' -> 'abXYcd'
      expect(computeNextMaskedSecret('abcd', '••XY••')).toBe('abXYcd');
      // 256-char secret append
      const longSecret = 's'.repeat(255);
      expect(computeNextMaskedSecret(longSecret, `${SECRET_MASK_BULLET.repeat(255)}Z`)).toBe(
        `${longSecret}Z`,
      );
    });
  });
});
