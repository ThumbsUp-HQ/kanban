// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import React from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router';
import {
  CustomFieldDefinitionEditor,
  normalizeScriptSource,
} from '../CustomFieldDefinitionEditor';
import * as api from '../api';

vi.mock('../api', async () => {
  const actual = await vi.importActual<typeof import('../api')>('../api');
  return {
    ...actual,
    fetchProjectCustomFields: vi.fn(),
    createCustomField: vi.fn(),
    updateCustomField: vi.fn(),
    deleteCustomField: vi.fn(),
    fetchFieldApprovals: vi.fn().mockResolvedValue([]),
    approveFieldEscalation: vi.fn(),
    testExecuteCustomField: vi.fn(),
  };
});

const mockDefinitions: api.CustomFieldDefinition[] = [
  {
    id: 'f-1',
    slug: 'cvss-score',
    name: 'CVSS Score',
    tier: 'wasm',
    output_format: 'severity_pill',
    output_format_metadata: {},
    script_source: 'return { level: "high", score: 8.8 };',
    target_scope: 'PROJECT',
    credential_mode: 'INVOKING_USER',
    egress_allowlist: [],
    manifest_sha256: 'a1b2c3d4e5f60718293a4b5c6d7e8f90123456789abcdef0123456789abcdef0',
    is_enabled: true,
    approval_status: 'APPROVED',
  },
  {
    id: 'f-2',
    slug: 'deploy-target',
    name: 'Deploy Target',
    tier: 'nsjail',
    output_format: 'text',
    output_format_metadata: { prefix: 'Env: ' },
    script_source: 'return "Prod";',
    target_scope: 'WORKSPACE',
    credential_mode: 'PROJECT_ADMIN_SP',
    egress_allowlist: ['/api/v1/projects/KAN'],
    manifest_sha256: 'b2c3d4e5f60718293a4b5c6d7e8f90123456789abcdef0123456789abcdef01',
    is_enabled: true,
    approval_status: 'PENDING',
  },
  {
    id: 'f-3',
    slug: 'minimal-field',
    name: 'Minimal Field',
    tier: 'wasm',
    output_format: 'text',
    output_format_metadata: {},
    target_scope: 'PROJECT',
    credential_mode: 'INVOKING_USER',
    egress_allowlist: [],
    is_enabled: true,
  },
  {
    id: 'f-4',
    slug: 'scalar-field',
    name: 'Scalar Field',
    tier: 'wasm',
    output_format: 'text',
    output_format_metadata: {},
    script_source: 'scalar: "Static Result"',
    target_scope: 'PROJECT',
    credential_mode: 'INVOKING_USER',
    egress_allowlist: [],
    is_enabled: true,
  },
  {
    id: 'f-5',
    slug: 'formula-field',
    name: 'Formula Field',
    tier: 'wasm',
    output_format: 'text',
    output_format_metadata: {},
    script_source: 'formula: issue.key + "-done"',
    target_scope: 'PROJECT',
    credential_mode: 'INVOKING_USER',
    egress_allowlist: [],
    is_enabled: true,
  },
];

const def0 = mockDefinitions[0];
const def1 = mockDefinitions[1];
if (!def0 || !def1) {
  throw new Error('mockDefinitions missing expected entries');
}

function renderEditor(
  isAdmin = true,
  systemStatus?: { tier_b_sandbox_available?: boolean },
) {
  const queryClient = new QueryClient({
    defaultOptions: {
      queries: { retry: false, staleTime: Infinity },
    },
  });
  if (systemStatus) {
    queryClient.setQueryData(['system', 'status'], {
      deployment_mode: 'standalone_embedded_pg',
      persistent_volume: false,
      air_gap_mode: false,
      local_llm_endpoint_host: null,
      ...systemStatus,
    });
  }
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter>
        <CustomFieldDefinitionEditor projectKey="KAN" isAdmin={isAdmin} />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('CustomFieldDefinitionEditor', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    Object.assign(navigator, {
      clipboard: {
        writeText: vi.fn().mockResolvedValue(undefined),
      },
    });
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it('renders uniform 404 page for non-admin callers (anti-enumeration S3.4)', () => {
    renderEditor(false);
    expect(screen.getByTestId('not-found-view')).toBeDefined();
    expect(screen.getByText('Not found or no access')).toBeDefined();
    expect(screen.queryByTestId('custom-fields-editor-layout')).toBeNull();
  });

  it('renders editor layout, definitions list, and manifest SHA chip for admin', async () => {
    vi.mocked(api.fetchProjectCustomFields).mockResolvedValue(mockDefinitions);

    renderEditor(true);

    expect(await screen.findByTestId('custom-fields-editor-layout')).toBeDefined();
    expect(screen.getByText('CVSS Score')).toBeDefined();
    expect(screen.getByText('Deploy Target')).toBeDefined();

    // Select first field
    fireEvent.click(screen.getByTestId('field-item-cvss-score'));

    // Manifest SHA chip
    const chip = screen.getByTestId('manifest-sha256-chip');
    expect(chip.textContent).toContain('a1b2c3d4e5f60718...');

    // Copy SHA button
    const copyBtn = screen.getByTestId('copy-manifest-sha-btn');
    expect(copyBtn.textContent).toContain('Copy');
    fireEvent.click(copyBtn);
    expect(copyBtn.textContent).toContain('Copied');
  });

  it('creates new custom field definition with validation', async () => {
    vi.mocked(api.fetchProjectCustomFields).mockResolvedValue([]);
    const createdField: api.CustomFieldDefinition = {
      id: 'f-new',
      slug: 'test-field',
      name: 'Test Field',
      tier: 'wasm',
      output_format: 'text',
      output_format_metadata: { max_length: 280 },
      script_source: 'return "ok";',
      target_scope: 'PROJECT',
      credential_mode: 'INVOKING_USER',
      egress_allowlist: [],
      manifest_sha256: 'c3d4e5f60718293a4b5c6d7e8f90123456789abcdef0123456789abcdef012',
      is_enabled: true,
    };
    vi.mocked(api.createCustomField).mockResolvedValue(createdField);

    renderEditor(true);

    await screen.findByTestId('custom-fields-editor-layout');

    // Fill form
    fireEvent.change(screen.getByTestId('field-name-input'), {
      target: { value: 'Test Field' },
    });
    fireEvent.change(screen.getByTestId('field-slug-input'), {
      target: { value: 'test-field' },
    });
    fireEvent.change(screen.getByTestId('output-format-select'), {
      target: { value: 'text' },
    });

    // Save
    fireEvent.click(screen.getByTestId('save-definition-btn'));

    await waitFor(() => {
      expect(api.createCustomField).toHaveBeenCalledWith(
        'KAN',
        expect.objectContaining({
          slug: 'test-field',
          name: 'Test Field',
          output_format: 'text',
        }),
      );
    });
  });

  it('prompts literal tamper warning dialog when editing script on approved field (S13.2)', async () => {
    vi.mocked(api.fetchProjectCustomFields).mockResolvedValue(mockDefinitions);
    vi.mocked(api.updateCustomField).mockResolvedValue({
      id: def0.id,
      slug: def0.slug,
      name: def0.name,
      tier: def0.tier,
      output_format: def0.output_format,
      output_format_metadata: def0.output_format_metadata,
      target_scope: def0.target_scope,
      credential_mode: def0.credential_mode,
      egress_allowlist: def0.egress_allowlist,
      is_enabled: def0.is_enabled,
      script_source: 'return { level: "critical", score: 9.9 };',
      approval_status: 'REVOKED',
    });

    renderEditor(true);

    // Select approved field
    fireEvent.click(await screen.findByTestId('field-item-cvss-score'));

    // Modify script source
    fireEvent.change(screen.getByTestId('script-source-textarea'), {
      target: { value: 'return { level: "critical", score: 9.9 };' },
    });

    // Click Save
    fireEvent.click(screen.getByTestId('save-definition-btn'));

    // Literal confirmation text
    expect(screen.getByTestId('tamper-confirm-dialog')).toBeDefined();
    expect(screen.getByTestId('tamper-warning-literal').textContent).toContain(
      'Saving changes manifest_sha256 and immediately revokes the current approval.',
    );
    expect(screen.getByTestId('tamper-old-sha').textContent).toBe(def0.manifest_sha256);
    expect(screen.getByTestId('tamper-new-sha')).toBeDefined();

    // Confirm save
    fireEvent.click(screen.getByTestId('confirm-tamper-save-btn'));

    await waitFor(() => {
      expect(api.updateCustomField).toHaveBeenCalledWith(
        'KAN',
        'f-1',
        expect.objectContaining({
          script_source: 'return { level: "critical", score: 9.9 };',
        }),
      );
    });
  });

  it('displays validation error on invalid format metadata JSON', async () => {
    vi.mocked(api.fetchProjectCustomFields).mockResolvedValue(mockDefinitions);

    renderEditor(true);

    fireEvent.click(await screen.findByTestId('field-item-cvss-score'));

    // Enter bad JSON
    fireEvent.change(screen.getByTestId('format-metadata-textarea'), {
      target: { value: '{ invalid_json: ' },
    });

    fireEvent.click(screen.getByTestId('save-definition-btn'));

    expect(
      screen.getByText('Invalid JSON in format metadata'),
    ).toBeDefined();
    expect(api.updateCustomField).not.toHaveBeenCalled();
  });

  it('deletes custom field definition', async () => {
    vi.mocked(api.fetchProjectCustomFields).mockResolvedValue(mockDefinitions);
    vi.mocked(api.deleteCustomField).mockResolvedValue();

    renderEditor(true);

    fireEvent.click(await screen.findByTestId('field-item-cvss-score'));

    const deleteBtn = screen.getByTestId('delete-field-btn');
    fireEvent.click(deleteBtn);

    await waitFor(() => {
      expect(api.deleteCustomField).toHaveBeenCalledWith('KAN', 'f-1');
    });
  });

  it('updates tier, target scope, and credential mode select inputs', async () => {
    vi.mocked(api.fetchProjectCustomFields).mockResolvedValue(mockDefinitions);

    renderEditor(true);

    fireEvent.click(await screen.findByTestId('field-item-cvss-score'));

    fireEvent.click(screen.getByTestId('custom-fields-advanced-tab'));

    fireEvent.change(screen.getByTestId('execution-tier-select'), {
      target: { value: 'nsjail' },
    });
    fireEvent.change(screen.getByTestId('target-scope-select'), {
      target: { value: 'WORKSPACE' },
    });
    fireEvent.change(screen.getByTestId('credential-mode-select'), {
      target: { value: 'PROJECT_ADMIN_SP' },
    });

    expect(screen.getByTestId<HTMLSelectElement>('execution-tier-select').value).toBe('nsjail');
    expect(screen.getByTestId<HTMLSelectElement>('target-scope-select').value).toBe('WORKSPACE');
    expect(screen.getByTestId<HTMLSelectElement>('credential-mode-select').value).toBe(
      'PROJECT_ADMIN_SP',
    );
  });

  it('renders Basic and Advanced tabs for admin and switches panels', async () => {
    vi.mocked(api.fetchProjectCustomFields).mockResolvedValue(mockDefinitions);

    renderEditor(true);

    expect(await screen.findByTestId('custom-fields-basic-tab')).toBeDefined();
    const advTab = screen.getByTestId('custom-fields-advanced-tab');
    expect(advTab).toBeDefined();

    expect(screen.getByTestId('custom-fields-basic-panel').hasAttribute('hidden')).toBe(false);
    expect(screen.getByTestId('custom-fields-advanced-panel').hasAttribute('hidden')).toBe(true);

    fireEvent.click(advTab);
    expect(screen.getByTestId('custom-fields-basic-panel').hasAttribute('hidden')).toBe(true);
    expect(screen.getByTestId('custom-fields-advanced-panel').hasAttribute('hidden')).toBe(false);
  });

  it('cancels tamper confirmation dialog without saving', async () => {
    vi.mocked(api.fetchProjectCustomFields).mockResolvedValue(mockDefinitions);

    renderEditor(true);

    fireEvent.click(await screen.findByTestId('field-item-cvss-score'));

    fireEvent.change(screen.getByTestId('script-source-textarea'), {
      target: { value: 'return 100;' },
    });

    fireEvent.click(screen.getByTestId('save-definition-btn'));

    expect(screen.getByTestId('tamper-confirm-dialog')).toBeDefined();

    fireEvent.click(screen.getByText('Cancel'));

    expect(screen.queryByTestId('tamper-confirm-dialog')).toBeNull();
    expect(api.updateCustomField).not.toHaveBeenCalled();
  });

  it('supports structured format metadata for text, number, and badge with raw JSON toggle and flavor guidance', () => {
    vi.mocked(api.fetchProjectCustomFields).mockResolvedValue([]);

    renderEditor(true);

    // Verify flavor guidance callout
    expect(screen.getByTestId('flavor-guidance-callout')).toBeDefined();
    expect(screen.getByTestId('flavor-guidance-callout').textContent).toContain('Tier A');

    // Default output format is 'text'
    expect(screen.getByTestId('structured-format-metadata')).toBeDefined();
    expect(screen.getByTestId('meta-text-max-length')).toBeDefined();

    // Toggle raw JSON
    const toggleRawBtn = screen.getByTestId('toggle-raw-metadata-btn');
    fireEvent.click(toggleRawBtn);
    expect(toggleRawBtn.textContent).toContain('Hide Raw JSON');

    // Change to number
    fireEvent.change(screen.getByTestId('output-format-select'), {
      target: { value: 'number' },
    });
    expect(screen.getByTestId('meta-number-precision')).toBeDefined();
    expect(screen.getByTestId('meta-number-unit-suffix')).toBeDefined();

    // Change to badge
    fireEvent.change(screen.getByTestId('output-format-select'), {
      target: { value: 'badge' },
    });
    expect(screen.getByTestId('meta-badge-color')).toBeDefined();
    expect(screen.getByTestId('meta-badge-labels')).toBeDefined();
  });

  it('resets form when clicking New Custom Field button', async () => {
    vi.mocked(api.fetchProjectCustomFields).mockResolvedValue(mockDefinitions);

    renderEditor(true);

    fireEvent.click(await screen.findByTestId('field-item-cvss-score'));
    expect(screen.getByTestId<HTMLInputElement>('field-name-input').value).toBe('CVSS Score');

    fireEvent.click(screen.getByTestId('create-new-field-btn'));

    expect(screen.getByTestId<HTMLInputElement>('field-name-input').value).toBe('');
    expect(screen.getByTestId<HTMLInputElement>('field-slug-input').value).toBe('');
  });

  it('displays submit error when createCustomField fails', async () => {
    vi.mocked(api.fetchProjectCustomFields).mockResolvedValue([]);
    vi.mocked(api.createCustomField).mockRejectedValueOnce(new Error('Slug conflict'));

    renderEditor(true);

    fireEvent.change(screen.getByTestId('field-name-input'), {
      target: { value: 'Conflict' },
    });
    fireEvent.change(screen.getByTestId('field-slug-input'), {
      target: { value: 'conflict' },
    });
    fireEvent.click(screen.getByTestId('save-definition-btn'));

    expect(await screen.findByText('Slug conflict')).toBeDefined();
  });

  it('displays submit error when updateCustomField fails', async () => {
    vi.mocked(api.fetchProjectCustomFields).mockResolvedValue(mockDefinitions);
    vi.mocked(api.updateCustomField).mockRejectedValueOnce(new Error('Update failed'));

    renderEditor(true);

    fireEvent.click(await screen.findByTestId('field-item-cvss-score'));

    fireEvent.change(screen.getByTestId('field-name-input'), {
      target: { value: 'New Name' },
    });
    fireEvent.click(screen.getByTestId('save-definition-btn'));

    expect(await screen.findByText('Update failed')).toBeDefined();
  });

  it('resets copy button text after 2 seconds', async () => {
    vi.mocked(api.fetchProjectCustomFields).mockResolvedValue(mockDefinitions);

    renderEditor(true);

    fireEvent.click(await screen.findByTestId('field-item-cvss-score'));

    vi.useFakeTimers();
    const copyBtn = screen.getByTestId('copy-manifest-sha-btn');
    fireEvent.click(copyBtn);
    expect(copyBtn.textContent).toContain('Copied');

    act(() => {
      vi.advanceTimersByTime(2000);
    });

    expect(copyBtn.textContent).toContain('Copy');
    vi.useRealTimers();
  });

  it('toggles is_enabled checkbox', async () => {
    vi.mocked(api.fetchProjectCustomFields).mockResolvedValue(mockDefinitions);

    renderEditor(true);

    fireEvent.click(await screen.findByTestId('field-item-cvss-score'));

    const checkbox = screen.getByTestId<HTMLInputElement>('is-enabled-checkbox');
    expect(checkbox.checked).toBe(true);

    fireEvent.click(checkbox);
    expect(checkbox.checked).toBe(false);
  });

  it('refetches definitions when child approval panel succeeds', async () => {
    vi.mocked(api.fetchProjectCustomFields).mockResolvedValue(mockDefinitions);
    vi.mocked(api.fetchFieldApprovals).mockResolvedValue([
      {
        id: 'appr-2',
        field_id: 'f-2',
        status: 'PENDING',
        target_scope: 'WORKSPACE',
        credential_mode: 'PROJECT_ADMIN_SP',
        manifest_sha256: def1.manifest_sha256 ?? '',
        justification: 'deploy access',
        created_at: '2026-11-13T10:00:00Z',
        updated_at: '2026-11-13T10:00:00Z',
      },
    ]);
    vi.mocked(api.approveFieldEscalation).mockResolvedValue({
      id: 'appr-2',
      field_id: 'f-2',
      status: 'APPROVED',
      target_scope: 'WORKSPACE',
      credential_mode: 'PROJECT_ADMIN_SP',
      manifest_sha256: def1.manifest_sha256 ?? '',
      justification: 'deploy access',
      created_at: '2026-11-13T10:00:00Z',
      updated_at: '2026-11-13T10:00:00Z',
    });

    renderEditor(true);

    fireEvent.click(await screen.findByTestId('field-item-deploy-target'));

    const ackCheckbox = await screen.findByTestId('sp-ack-checkbox');
    fireEvent.click(ackCheckbox);

    const approveBtn = screen.getByTestId('approve-escalation-btn');
    fireEvent.click(approveBtn);

    await waitFor(() => {
      expect(api.approveFieldEscalation).toHaveBeenCalled();
    });
  });

  it('triggers tamper confirmation when format metadata is modified on approved field', async () => {
    vi.mocked(api.fetchProjectCustomFields).mockResolvedValue(mockDefinitions);

    renderEditor(true);

    fireEvent.click(await screen.findByTestId('field-item-cvss-score'));

    fireEvent.change(screen.getByTestId('format-metadata-textarea'), {
      target: { value: JSON.stringify({ custom_opt: true }) },
    });
    fireEvent.click(screen.getByTestId('save-definition-btn'));

    expect(screen.getByTestId('tamper-confirm-dialog')).toBeDefined();
  });

  it('saves field with empty metadata string parsing to empty object', async () => {
    vi.mocked(api.fetchProjectCustomFields).mockResolvedValue([]);
    vi.mocked(api.createCustomField).mockResolvedValue(def0);

    renderEditor(true);

    fireEvent.change(screen.getByTestId('field-name-input'), {
      target: { value: 'Empty Meta Field' },
    });
    fireEvent.change(screen.getByTestId('field-slug-input'), {
      target: { value: 'empty-meta' },
    });
    fireEvent.change(screen.getByTestId('format-metadata-textarea'), {
      target: { value: '' },
    });
    fireEvent.click(screen.getByTestId('save-definition-btn'));

    await waitFor(() => {
      expect(api.createCustomField).toHaveBeenCalledWith(
        'KAN',
        expect.objectContaining({
          output_format_metadata: {},
        }),
      );
    });
  });

  it('updates metadata template when output format changes', () => {
    vi.mocked(api.fetchProjectCustomFields).mockResolvedValue([]);

    renderEditor(true);

    fireEvent.change(screen.getByTestId('output-format-select'), {
      target: { value: 'badge' },
    });
    const textarea = screen.getByTestId<HTMLTextAreaElement>('format-metadata-textarea');
    expect(textarea.value).toContain('color_token');

    fireEvent.change(screen.getByTestId('output-format-select'), {
      target: { value: 'number' },
    });
    expect(textarea.value).toContain('maximum_fraction_digits');
  });

  it('saves approved field without tamper dialog when neither script nor metadata changed', async () => {
    vi.mocked(api.fetchProjectCustomFields).mockResolvedValue(mockDefinitions);
    vi.mocked(api.updateCustomField).mockResolvedValue(def0);

    renderEditor(true);

    fireEvent.click(await screen.findByTestId('field-item-cvss-score'));

    // Change only the name, leaving script and meta untouched
    fireEvent.change(screen.getByTestId('field-name-input'), {
      target: { value: 'CVSS Score Updated' },
    });
    fireEvent.click(screen.getByTestId('save-definition-btn'));

    expect(screen.queryByTestId('tamper-confirm-dialog')).toBeNull();
    await waitFor(() => {
      expect(api.updateCustomField).toHaveBeenCalled();
    });
  });

  it('handles selecting field with undefined script_source and egress_allowlist', async () => {
    vi.mocked(api.fetchProjectCustomFields).mockResolvedValue(mockDefinitions);

    renderEditor(true);

    fireEvent.click(await screen.findByTestId('field-item-minimal-field'));
    expect(screen.getByTestId<HTMLTextAreaElement>('script-source-textarea').value).toBe('');
  });

  it('switches field flavors and updates starter templates and tier', () => {
    vi.mocked(api.fetchProjectCustomFields).mockResolvedValue([]);

    renderEditor(true);

    const flavorSelect = screen.getByTestId<HTMLSelectElement>('field-flavor-select');
    const scriptArea = screen.getByTestId<HTMLTextAreaElement>('script-source-textarea');

    // Switch to formula
    fireEvent.change(flavorSelect, { target: { value: 'formula' } });
    expect(flavorSelect.value).toBe('formula');
    expect(scriptArea.value).toContain('formula:');

    // Switch to wasm
    fireEvent.change(flavorSelect, { target: { value: 'wasm' } });
    expect(flavorSelect.value).toBe('wasm');
    expect(scriptArea.value).toContain('WebAssembly Tier A Module');

    // Switch to nsjail
    fireEvent.change(flavorSelect, { target: { value: 'nsjail' } });
    expect(flavorSelect.value).toBe('nsjail');
    expect(scriptArea.value).toContain('Tier B nsjail container Python script');

    // Switch back to scalar
    fireEvent.change(flavorSelect, { target: { value: 'scalar' } });
    expect(flavorSelect.value).toBe('scalar');
    expect(scriptArea.value).toContain('scalar:');
  });

  it('enlarges metadata JSON textarea to rows=8 and uses /v-safe slug pattern', () => {
    vi.mocked(api.fetchProjectCustomFields).mockResolvedValue([]);

    renderEditor(true);

    const metaArea = screen.getByTestId<HTMLTextAreaElement>('format-metadata-textarea');
    expect(metaArea.getAttribute('rows')).toBe('8');

    const slugInput = screen.getByTestId<HTMLInputElement>('field-slug-input');
    const pattern = slugInput.getAttribute('pattern') ?? '';
    expect(pattern).toBe('^[a-z0-9][a-z0-9\\-]{1,62}$');
    expect(() => new RegExp(pattern, 'v')).not.toThrow();
    const regV = new RegExp(pattern, 'v');
    expect(regV.test('cvss-score')).toBe(true);
    expect(regV.test('a-1')).toBe(true);
    expect(regV.test('-invalid')).toBe(false);
  });

  it('renders dual-control explanation banner immediately on scope selection before save', () => {
    vi.mocked(api.fetchProjectCustomFields).mockResolvedValue([]);

    renderEditor(true);

    // Initial PROJECT scope does not show dual control banner
    expect(screen.queryByTestId('dual-control-explanation-banner')).toBeNull();

    // Select WORKSPACE scope
    const scopeSelect = screen.getByTestId<HTMLSelectElement>('target-scope-select');
    fireEvent.change(scopeSelect, { target: { value: 'WORKSPACE' } });

    // Banner renders immediately
    const banner = screen.getByTestId('dual-control-explanation-banner');
    expect(banner).toBeDefined();
    expect(banner.textContent).toContain('Dual-Control Policy:');
    expect(banner.textContent).toContain('WORKSPACE_ADMIN');
    expect(banner.textContent).toContain('Self-approval is blocked (403 Forbidden)');

    // Switch to SERVER scope
    fireEvent.change(scopeSelect, { target: { value: 'SERVER' } });
    expect(banner.textContent).toContain('SERVER_ADMIN');

    // Switch back to PROJECT scope
    fireEvent.change(scopeSelect, { target: { value: 'PROJECT' } });
    expect(screen.queryByTestId('dual-control-explanation-banner')).toBeNull();
  });

  it('evaluates test execute against chosen issue with latency, pill, and logs', async () => {
    vi.mocked(api.fetchProjectCustomFields).mockResolvedValue([]);
    const testResult: api.CustomFieldTestExecuteResult = {
      output_format: 'text',
      value: 'Verified Build',
      status: 'SUCCESS',
      latency_ms: 14.8,
      logs: 'AST safe evaluation succeeded in 14.8ms',
    };
    vi.mocked(api.testExecuteCustomField).mockResolvedValue(testResult);

    renderEditor(true);

    const issueKeyInput = screen.getByTestId<HTMLInputElement>('test-issue-key-input');
    const executeBtn = screen.getByTestId('test-execute-btn');

    fireEvent.change(issueKeyInput, { target: { value: 'KAN-99' } });
    fireEvent.click(executeBtn);

    expect(await screen.findByTestId('test-execute-result-panel')).toBeDefined();
    expect(screen.getByTestId('test-latency').textContent).toContain('14.8 ms');
    expect(screen.getByTestId('test-output-pill').textContent).toContain('Verified Build');
    expect(screen.getByTestId('test-logs').textContent).toContain('AST safe evaluation succeeded');
  });

  it('displays test execute error when metadata is invalid JSON or api throws', async () => {
    vi.mocked(api.fetchProjectCustomFields).mockResolvedValue([]);
    renderEditor(true);

    const issueKeyInput = screen.getByTestId<HTMLInputElement>('test-issue-key-input');
    const executeBtn = screen.getByTestId('test-execute-btn');

    // Invalid JSON in metadata
    fireEvent.change(screen.getByTestId('format-metadata-textarea'), {
      target: { value: 'invalid json{' },
    });
    fireEvent.change(issueKeyInput, { target: { value: 'KAN-99' } });
    fireEvent.click(executeBtn);

    expect(await screen.findByTestId('test-execute-error')).toBeDefined();
    expect(screen.getByTestId('test-execute-error').textContent).toContain('Invalid JSON in format metadata');

    // API error
    fireEvent.change(screen.getByTestId('format-metadata-textarea'), {
      target: { value: '{}' },
    });
    vi.mocked(api.testExecuteCustomField).mockRejectedValue(new Error('Issue not found or sandbox unavailable'));
    fireEvent.click(executeBtn);

    expect(await screen.findByTestId('test-execute-error')).toBeDefined();
    expect(screen.getByTestId('test-execute-error').textContent).toContain('Issue not found or sandbox unavailable');
  });

  it('detects flavor correctly when selecting scalar and formula fields', async () => {
    vi.mocked(api.fetchProjectCustomFields).mockResolvedValue(mockDefinitions);

    renderEditor(true);

    // Select scalar field
    fireEvent.click(await screen.findByTestId('field-item-scalar-field'));
    expect(screen.getByTestId<HTMLSelectElement>('field-flavor-select').value).toBe('scalar');

    // Select formula field
    fireEvent.click(screen.getByTestId('field-item-formula-field'));
    expect(screen.getByTestId<HTMLSelectElement>('field-flavor-select').value).toBe('formula');
  });

  it('toggles tabs between basic and advanced and back to basic', () => {
    vi.mocked(api.fetchProjectCustomFields).mockResolvedValue([]);
    renderEditor(true);

    const advancedTab = screen.getByTestId('custom-fields-advanced-tab');
    const basicTab = screen.getByTestId('custom-fields-basic-tab');

    fireEvent.click(advancedTab);
    expect(screen.getByTestId('custom-fields-advanced-panel').hidden).toBe(false);
    expect(screen.getByTestId('custom-fields-basic-panel').hidden).toBe(true);

    fireEvent.click(basicTab);
    expect(screen.getByTestId('custom-fields-basic-panel').hidden).toBe(false);
    expect(screen.getByTestId('custom-fields-advanced-panel').hidden).toBe(true);
  });

  it('handles invalid metadata JSON while rendered output pill is visible', async () => {
    vi.mocked(api.fetchProjectCustomFields).mockResolvedValue([]);
    const testResult: api.CustomFieldTestExecuteResult = {
      output_format: 'text',
      value: 'Rendered with fallback meta',
      status: 'SUCCESS',
      latency_ms: 10,
      logs: 'ok',
    };
    vi.mocked(api.testExecuteCustomField).mockResolvedValue(testResult);

    renderEditor(true);

    const issueKeyInput = screen.getByTestId<HTMLInputElement>('test-issue-key-input');
    const executeBtn = screen.getByTestId('test-execute-btn');

    fireEvent.change(issueKeyInput, { target: { value: 'KAN-1' } });
    fireEvent.click(executeBtn);

    expect(await screen.findByTestId('test-execute-result-panel')).toBeDefined();

    // Now corrupt metadata text to trigger catch in output pill render
    fireEvent.change(screen.getByTestId('format-metadata-textarea'), {
      target: { value: 'bad json{' },
    });

    expect(screen.getByTestId('test-output-pill')).toBeDefined();
  });

  it('displays error when executing test without providing issue key', async () => {
    vi.mocked(api.fetchProjectCustomFields).mockResolvedValue([]);
    renderEditor(true);

    const executeBtn = screen.getByTestId('test-execute-btn');
    fireEvent.click(executeBtn);

    const err = await screen.findByTestId('test-execute-error');
    expect(err.textContent).toContain('Please provide an issue key to test execute');
  });

  it('keeps existing scriptSource when changing format on an already selected field', async () => {
    vi.mocked(api.fetchProjectCustomFields).mockResolvedValue(mockDefinitions);
    renderEditor(true);

    fireEvent.click(await screen.findByTestId('field-item-cvss-score'));
    const scriptArea = screen.getByTestId<HTMLTextAreaElement>('script-source-textarea');
    const originalScript = scriptArea.value;

    fireEvent.change(screen.getByTestId('output-format-select'), {
      target: { value: 'badge' },
    });
    expect(scriptArea.value).toBe(originalScript);
  });

  it('copies SHA safely when navigator.clipboard is unavailable', async () => {
    vi.mocked(api.fetchProjectCustomFields).mockResolvedValue(mockDefinitions);
    renderEditor(true);

    fireEvent.click(await screen.findByTestId('field-item-cvss-score'));
    const copyBtn = screen.getByTestId('copy-manifest-sha-btn');

    const originalClipboard = navigator.clipboard;
    Object.defineProperty(navigator, 'clipboard', {
      value: undefined,
      configurable: true,
    });

    fireEvent.click(copyBtn);
    expect(copyBtn.textContent).toContain('Copied');

    Object.defineProperty(navigator, 'clipboard', {
      value: originalClipboard,
      configurable: true,
    });
  });

  it('renders FieldHelpHint components across all fields in basic and advanced tabs', () => {
    vi.mocked(api.fetchProjectCustomFields).mockResolvedValue([]);
    renderEditor(true);

    // Basic tab hints
    expect(screen.getByTestId('hint-field-name')).toBeDefined();
    expect(screen.getByTestId('hint-field-slug')).toBeDefined();
    expect(screen.getByTestId('hint-field-flavor')).toBeDefined();
    expect(screen.getByTestId('hint-output-format')).toBeDefined();
    expect(screen.getByTestId('hint-format-metadata')).toBeDefined();
    expect(screen.getByTestId('hint-script-source')).toBeDefined();

    // Switch to advanced tab
    fireEvent.click(screen.getByTestId('custom-fields-advanced-tab'));

    expect(screen.getByTestId('hint-execution-tier')).toBeDefined();
    expect(screen.getByTestId('hint-target-scope')).toBeDefined();
    expect(screen.getByTestId('hint-credential-mode')).toBeDefined();
    expect(screen.getByTestId('hint-egress-allowlist')).toBeDefined();
  });

  it('renders Starter Presets and Flavor Decision Matrix when creating a new field', () => {
    vi.mocked(api.fetchProjectCustomFields).mockResolvedValue([]);
    renderEditor(true);

    expect(screen.getByTestId('custom-fields-starter-toolkit')).toBeDefined();
    expect(screen.getByTestId('flavor-decision-matrix')).toBeDefined();
    expect(screen.getByTestId('preset-gallery-section')).toBeDefined();
  });

  it('updates form flavor and template when selecting a flavor from Flavor Decision Matrix', () => {
    vi.mocked(api.fetchProjectCustomFields).mockResolvedValue([]);
    renderEditor(true);

    // Open matrix
    fireEvent.click(screen.getByTestId('toggle-flavor-matrix-btn'));
    expect(screen.getByTestId('flavor-matrix-content')).toBeDefined();

    // Select WebAssembly
    fireEvent.click(screen.getByTestId('select-flavor-btn-wasm'));

    expect(screen.getByTestId<HTMLSelectElement>('field-flavor-select').value).toBe('wasm');
    expect(screen.getByTestId<HTMLTextAreaElement>('script-source-textarea').value).toContain(
      'WebAssembly Tier A Module',
    );

    // Select nsjail
    fireEvent.click(screen.getByTestId('select-flavor-btn-nsjail'));
    expect(screen.getByTestId<HTMLSelectElement>('field-flavor-select').value).toBe('nsjail');
    expect(screen.getByTestId<HTMLTextAreaElement>('script-source-textarea').value).toContain(
      'Tier B nsjail container Python script',
    );
  });

  it('allows dismissing undo strip via dismiss button', () => {
    vi.mocked(api.fetchProjectCustomFields).mockResolvedValue([]);
    renderEditor(true);

    fireEvent.click(screen.getByTestId('use-preset-btn-cvss-score'));
    expect(screen.getByTestId('preset-undo-strip')).toBeDefined();

    fireEvent.click(screen.getByTestId('preset-dismiss-undo-btn'));
    expect(screen.queryByTestId('preset-undo-strip')).toBeNull();
  });

  it('applies preset from PresetGallery into form fields', () => {
    vi.mocked(api.fetchProjectCustomFields).mockResolvedValue([]);
    renderEditor(true);

    // Apply CVSS Score preset
    fireEvent.click(screen.getByTestId('use-preset-btn-cvss-score'));

    expect(screen.getByTestId<HTMLInputElement>('field-name-input').value).toBe(
      'CVSS 3.1 / 4.0 Score',
    );
    expect(screen.getByTestId<HTMLInputElement>('field-slug-input').value).toBe('cvss-score');
    expect(screen.getByTestId<HTMLSelectElement>('field-flavor-select').value).toBe('wasm');
    expect(screen.getByTestId<HTMLSelectElement>('output-format-select').value).toBe(
      'severity_pill',
    );
    expect(screen.getByTestId<HTMLTextAreaElement>('script-source-textarea').value).toContain(
      'WebAssembly Tier A Module',
    );
  });

  it('supports non-destructive undo after applying a preset', () => {
    vi.mocked(api.fetchProjectCustomFields).mockResolvedValue([]);
    renderEditor(true);

    // Type custom name
    fireEvent.change(screen.getByTestId('field-name-input'), {
      target: { value: 'My Custom SLA Field' },
    });
    fireEvent.change(screen.getByTestId('field-slug-input'), {
      target: { value: 'my-custom-sla' },
    });

    // Form is now dirty, click Use Preset on blocker count
    fireEvent.click(screen.getByTestId('use-preset-btn-blocker-count'));

    // Confirm dialog appears
    expect(screen.getByTestId('preset-dirty-confirm-dialog')).toBeDefined();
    fireEvent.click(screen.getByTestId('preset-confirm-overwrite-btn'));

    // Blocker count applied
    expect(screen.getByTestId<HTMLInputElement>('field-name-input').value).toBe('Blocker Count');
    expect(screen.getByTestId('preset-undo-strip')).toBeDefined();

    // Click Undo
    fireEvent.click(screen.getByTestId('preset-undo-btn'));

    // Restores original values
    expect(screen.getByTestId<HTMLInputElement>('field-name-input').value).toBe(
      'My Custom SLA Field',
    );
    expect(screen.getByTestId<HTMLInputElement>('field-slug-input').value).toBe('my-custom-sla');
  });

  it('allows updating egress allowlist and submits it in create mutation', async () => {
    vi.mocked(api.fetchProjectCustomFields).mockResolvedValue([]);
    vi.mocked(api.createCustomField).mockResolvedValue(def0);

    renderEditor(true);

    fireEvent.change(screen.getByTestId('field-name-input'), {
      target: { value: 'PR Egress Field' },
    });
    fireEvent.change(screen.getByTestId('field-slug-input'), {
      target: { value: 'pr-egress-field' },
    });

    // Advanced tab egress allowlist
    fireEvent.click(screen.getByTestId('custom-fields-advanced-tab'));
    const egressArea = screen.getByTestId<HTMLTextAreaElement>('egress-allowlist-textarea');
    fireEvent.change(egressArea, {
      target: { value: 'api.github.com\n127.0.0.1' },
    });

    fireEvent.click(screen.getByTestId('save-definition-btn'));

    await waitFor(() => {
      expect(api.createCustomField).toHaveBeenCalledWith(
        'KAN',
        expect.objectContaining({
          name: 'PR Egress Field',
          slug: 'pr-egress-field',
          egress_allowlist: ['api.github.com', '127.0.0.1'],
        }),
      );
    });
  });

  it('renders standalone guidance callout and disables nsjail options when tier_b_sandbox_available is false', async () => {
    vi.mocked(api.fetchProjectCustomFields).mockResolvedValue(mockDefinitions);

    renderEditor(true, { tier_b_sandbox_available: false });

    // 1. Guidance callout with links
    const callout = screen.getByTestId('standalone-guidance-callout');
    expect(callout).toBeDefined();
    expect(callout.textContent).toContain('Standalone Mode Active:');
    expect(callout.textContent).toContain('Scalar (<1ms), Formula (<5ms), and WebAssembly (<25ms)');

    const guideLink = screen.getByTestId<HTMLAnchorElement>('link-guide-custom-fields');
    expect(guideLink.getAttribute('href')).toBe('/docs/guide-custom-fields#what-custom-fields-do-and-where-values-appear');

    const promoteLink = screen.getByTestId<HTMLAnchorElement>('link-promote-multi-container');
    expect(promoteLink.getAttribute('href')).toBe('/admin/standalone');

    // 2. Field flavor nsjail option disabled with badge
    const flavorSelect = screen.getByTestId<HTMLSelectElement>('field-flavor-select');
    const nsjailFlavorOpt = flavorSelect.querySelector<HTMLOptionElement>('option[value="nsjail"]');
    expect(nsjailFlavorOpt?.disabled).toBe(true);
    const flavorBadge = screen.getByTestId('flavor-nsjail-disabled-badge');
    expect(flavorBadge).toBeDefined();
    expect(flavorBadge.textContent).toContain('nsjail option requires Multi-Container Compose');

    // 3. Execution tier nsjail option disabled with badge in Advanced tab
    fireEvent.click(screen.getByTestId('custom-fields-advanced-tab'));
    const tierSelect = screen.getByTestId<HTMLSelectElement>('execution-tier-select');
    const nsjailTierOpt = tierSelect.querySelector<HTMLOptionElement>('option[value="nsjail"]');
    expect(nsjailTierOpt?.disabled).toBe(true);
    const tierBadge = screen.getByTestId('tier-nsjail-disabled-badge');
    expect(tierBadge).toBeDefined();
    expect(tierBadge.textContent).toContain('nsjail option requires Multi-Container Compose');

    // 4. Pre-existing nsjail field selection shows warning banner
    await waitFor(() => {
      expect(screen.getByTestId('field-item-deploy-target')).toBeDefined();
    });
    fireEvent.click(screen.getByTestId('field-item-deploy-target'));

    const warningBanner = screen.getByTestId('preexisting-nsjail-warning-banner');
    expect(warningBanner).toBeDefined();
    expect(warningBanner.textContent).toContain('Pre-Existing nsjail Field (Imported from Backup)');
  });

  it('enables nsjail options and hides guidance callout when tier_b_sandbox_available is true', () => {
    vi.mocked(api.fetchProjectCustomFields).mockResolvedValue(mockDefinitions);

    renderEditor(true, { tier_b_sandbox_available: true });

    // Callout not present
    expect(screen.queryByTestId('standalone-guidance-callout')).toBeNull();

    // Flavor nsjail option enabled and badge not present
    const flavorSelect = screen.getByTestId<HTMLSelectElement>('field-flavor-select');
    const nsjailFlavorOpt = flavorSelect.querySelector<HTMLOptionElement>('option[value="nsjail"]');
    expect(nsjailFlavorOpt?.disabled).toBe(false);
    expect(screen.queryByTestId('flavor-nsjail-disabled-badge')).toBeNull();

    // Tier nsjail option enabled and badge not present in Advanced tab
    fireEvent.click(screen.getByTestId('custom-fields-advanced-tab'));
    const tierSelect = screen.getByTestId<HTMLSelectElement>('execution-tier-select');
    const nsjailTierOpt = tierSelect.querySelector<HTMLOptionElement>('option[value="nsjail"]');
    expect(nsjailTierOpt?.disabled).toBe(false);
    expect(screen.queryByTestId('tier-nsjail-disabled-badge')).toBeNull();

    // Pre-existing warning banner not present
    expect(screen.queryByTestId('preexisting-nsjail-warning-banner')).toBeNull();
  });

  describe('normalizeScriptSource helper', () => {
    it('normalizes bare formula expressions and preserves already-prefixed scripts', () => {
      expect(normalizeScriptSource('formula', 'a + b')).toBe('formula: a + b');
      expect(normalizeScriptSource('formula', 'formula: a + b')).toBe('formula: a + b');
      expect(normalizeScriptSource('formula', 'return a + b')).toBe('return a + b');
      expect(normalizeScriptSource('formula', '   ')).toBe('   ');
      expect(normalizeScriptSource('scalar', '42')).toBe('scalar: 42');
      expect(normalizeScriptSource('scalar', 'scalar: 42')).toBe('scalar: 42');
      expect(normalizeScriptSource('wasm', 'AGFzbQE...')).toBe('AGFzbQE...');
      expect(normalizeScriptSource('nsjail', 'import sys')).toBe('import sys');
    });
  });

  it('normalizes bare formula expression on Test Execute and Save (KAN-32)', async () => {
    vi.mocked(api.fetchProjectCustomFields).mockResolvedValue([]);
    const testResult: api.CustomFieldTestExecuteResult = {
      output_format: 'text',
      value: 'critical',
      status: 'SUCCESS',
      latency_ms: 5,
      logs: 'ok',
    };
    vi.mocked(api.testExecuteCustomField).mockResolvedValue(testResult);
    vi.mocked(api.createCustomField).mockResolvedValue(def0);

    renderEditor(true);

    // Switch flavor to formula
    fireEvent.change(screen.getByTestId('field-flavor-select'), {
      target: { value: 'formula' },
    });

    // Enter bare expression without "formula: " prefix
    const bareExpr = '{"level": "critical"} if priority == "URGENT" else {"level": "medium"}';
    fireEvent.change(screen.getByTestId('script-source-textarea'), {
      target: { value: bareExpr },
    });

    // Test Execute with bare expression
    fireEvent.change(screen.getByTestId('test-issue-key-input'), {
      target: { value: 'KAN-42' },
    });
    fireEvent.click(screen.getByTestId('test-execute-btn'));

    await waitFor(() => {
      expect(api.testExecuteCustomField).toHaveBeenCalledWith(
        'KAN',
        expect.objectContaining({
          issue_key: 'KAN-42',
          script_source: `formula: ${bareExpr}`,
        }),
      );
    });

    // Save with bare expression
    fireEvent.change(screen.getByTestId('field-name-input'), { target: { value: 'Formula Field' } });
    fireEvent.change(screen.getByTestId('field-slug-input'), { target: { value: 'formula-field' } });
    fireEvent.click(screen.getByTestId('save-definition-btn'));

    await waitFor(() => {
      expect(api.createCustomField).toHaveBeenCalledWith(
        'KAN',
        expect.objectContaining({
          script_source: `formula: ${bareExpr}`,
        }),
      );
    });
  });

  it('supports editing structured format metadata fields for text, number, and badge and toggling raw JSON (KAN-427)', async () => {
    vi.mocked(api.fetchProjectCustomFields).mockResolvedValue(mockDefinitions);
    renderEditor(true);

    // Open advanced section
    const advToggle = await screen.findByTestId('custom-field-advanced-section-toggle');
    fireEvent.click(advToggle);

    expect(screen.getByTestId('structured-format-metadata')).toBeDefined();

    // 1. Text format inputs
    fireEvent.change(screen.getByTestId('output-format-select'), { target: { value: 'text' } });
    expect(screen.getByTestId('structured-meta-text')).toBeDefined();

    const maxLengthInput = screen.getByTestId('meta-text-max-length');
    fireEvent.change(maxLengthInput, { target: { value: '500' } });

    const prefixInput = screen.getByTestId('meta-text-prefix');
    fireEvent.change(prefixInput, { target: { value: 'SEC-' } });

    const monospaceCheckbox = screen.getByTestId('meta-text-monospace');
    fireEvent.click(monospaceCheckbox);
    expect((monospaceCheckbox as HTMLInputElement).checked).toBe(true);

    // 2. Number format inputs
    fireEvent.change(screen.getByTestId('output-format-select'), { target: { value: 'number' } });
    expect(screen.getByTestId('structured-meta-number')).toBeDefined();

    const precisionInput = screen.getByTestId('meta-number-precision');
    fireEvent.change(precisionInput, { target: { value: '4' } });

    const unitSuffixInput = screen.getByTestId('meta-number-unit-suffix');
    fireEvent.change(unitSuffixInput, { target: { value: 'pts' } });

    const currencyInput = screen.getByTestId('meta-number-currency');
    fireEvent.change(currencyInput, { target: { value: '$' } });

    // 3. Badge format inputs
    fireEvent.change(screen.getByTestId('output-format-select'), { target: { value: 'badge' } });
    expect(screen.getByTestId('structured-meta-badge')).toBeDefined();

    const colorInput = screen.getByTestId('meta-badge-color');
    fireEvent.change(colorInput, { target: { value: 'success' } });

    const labelsInput = screen.getByTestId('meta-badge-labels');
    fireEvent.change(labelsInput, { target: { value: 'PASS, WARN, FAIL' } });

    // 4. Toggle raw JSON metadata view
    const toggleRawBtn = screen.getByTestId('toggle-raw-metadata-btn');
    fireEvent.click(toggleRawBtn);
    expect(screen.getByTestId('format-metadata-textarea')).toBeDefined();

    // Toggle back to structured
    fireEvent.click(toggleRawBtn);
    expect(screen.getByTestId('structured-meta-badge')).toBeDefined();
  });

  it('covers badge metadata fallbacks when color_token and allowed_labels are missing', async () => {
    vi.mocked(api.fetchProjectCustomFields).mockResolvedValue(mockDefinitions);
    renderEditor(true);

    const advToggle = await screen.findByTestId('custom-field-advanced-section-toggle');
    fireEvent.click(advToggle);

    // Switch to badge without existing metadata
    fireEvent.change(screen.getByTestId('output-format-select'), { target: { value: 'badge' } });
    expect(screen.getByTestId<HTMLInputElement>('meta-badge-color').value).toBe('info');
    expect(screen.getByTestId<HTMLInputElement>('meta-badge-labels').value).toBe('Active, Verified');
  });

  it('covers number metadata fallbacks when precision and unit suffix are missing', async () => {
    vi.mocked(api.fetchProjectCustomFields).mockResolvedValue(mockDefinitions);
    renderEditor(true);

    const advToggle = await screen.findByTestId('custom-field-advanced-section-toggle');
    fireEvent.click(advToggle);

    fireEvent.change(screen.getByTestId('output-format-select'), { target: { value: 'number' } });
    // Clear raw metadata to empty object
    fireEvent.click(screen.getByTestId('toggle-raw-metadata-btn'));
    fireEvent.change(screen.getByTestId('format-metadata-textarea'), { target: { value: '{}' } });
    fireEvent.click(screen.getByTestId('toggle-raw-metadata-btn'));

    expect(screen.getByTestId<HTMLInputElement>('meta-number-precision').value).toBe('2');
    expect(screen.getByTestId<HTMLInputElement>('meta-number-unit-suffix').value).toBe('');
  });

  it('covers tamper warning display when selectedField has no manifest_sha256', async () => {
    const fieldWithoutSha: api.CustomFieldDefinition[] = [
      {
        ...def0,
        manifest_sha256: null,
        approval_status: 'APPROVED',
      },
    ];
    vi.mocked(api.fetchProjectCustomFields).mockResolvedValue(fieldWithoutSha);
    renderEditor(true);

    fireEvent.click(await screen.findByTestId('field-item-cvss-score'));

    // Modify script source to trigger tamper warning
    fireEvent.change(screen.getByTestId('script-source-textarea'), {
      target: { value: 'return 100;' },
    });
    fireEvent.click(screen.getByTestId('save-definition-btn'));

    // Tamper dialog should show 'unknown' for old SHA
    expect(await screen.findByTestId('tamper-old-sha')).toBeDefined();
    expect(screen.getByTestId('tamper-old-sha').textContent).toContain('unknown');
  });

  it('renders FieldHelpHint components on all structured format inputs in AdvancedSection with explicit defaultValue and validValues (KAN-507)', async () => {
    vi.mocked(api.fetchProjectCustomFields).mockResolvedValue(mockDefinitions);
    renderEditor(true);

    // Open advanced section
    const advToggle = await screen.findByTestId('custom-field-advanced-section-toggle');
    fireEvent.click(advToggle);

    // 1. Text format structured hints
    fireEvent.change(screen.getByTestId('output-format-select'), { target: { value: 'text' } });
    expect(screen.getByTestId('hint-meta-text-max-length')).toBeDefined();
    expect(screen.getByTestId('hint-meta-text-prefix')).toBeDefined();
    expect(screen.getByTestId('hint-meta-text-monospace')).toBeDefined();

    // Trigger max-length hint popover
    fireEvent.click(screen.getByTestId('hint-meta-text-max-length'));
    expect(screen.getByText('Maximum character limit enforced on field text values.')).toBeDefined();

    // 2. Number format structured hints
    fireEvent.change(screen.getByTestId('output-format-select'), { target: { value: 'number' } });
    expect(screen.getByTestId('hint-meta-number-precision')).toBeDefined();
    expect(screen.getByTestId('hint-meta-number-unit-suffix')).toBeDefined();
    expect(screen.getByTestId('hint-meta-number-currency')).toBeDefined();

    // Trigger number precision hint popover
    fireEvent.click(screen.getByTestId('hint-meta-number-precision'));
    expect(screen.getByText('Maximum decimal fraction digits displayed for numeric values.')).toBeDefined();

    // 3. Badge format structured hints
    fireEvent.change(screen.getByTestId('output-format-select'), { target: { value: 'badge' } });
    expect(screen.getByTestId('hint-meta-badge-color')).toBeDefined();
    expect(screen.getByTestId('hint-meta-badge-labels')).toBeDefined();

    // Trigger badge color hint popover
    fireEvent.click(screen.getByTestId('hint-meta-badge-color'));
    expect(screen.getByText('Semantic theme color variant applied to the badge pill.')).toBeDefined();
  });

  it('enforces adjacent sibling structure for all FieldHelpHint components and labels without nesting (KAN-507)', async () => {
    vi.mocked(api.fetchProjectCustomFields).mockResolvedValue(mockDefinitions);
    const { container } = renderEditor(true);

    // Open advanced section
    const advToggle = await screen.findByTestId('custom-field-advanced-section-toggle');
    fireEvent.click(advToggle);

    // Switch to text format to mount structured inputs
    fireEvent.change(screen.getByTestId('output-format-select'), { target: { value: 'text' } });

    // Invariant: ZERO button.field-help-hint inside any label
    const allLabels = container.querySelectorAll('label');
    allLabels.forEach((label) => {
      const nestedButton = label.querySelector('button.field-help-hint');
      expect(nestedButton).toBeNull();
    });

    // Invariant: .custom-field-structured-label-row has both label and FieldHelpHint as adjacent siblings
    const structuredLabelRows = container.querySelectorAll('.custom-field-structured-label-row');
    expect(structuredLabelRows.length).toBeGreaterThanOrEqual(3);
    structuredLabelRows.forEach((row) => {
      const label = row.querySelector('label');
      const hint = row.querySelector('.field-help-hint');
      expect(label).not.toBeNull();
      expect(hint).not.toBeNull();
      expect(label?.parentElement).toBe(row);
      expect(hint?.parentElement).toBe(row);
    });

    // Invariant: .custom-field-label-row has both label and FieldHelpHint as adjacent siblings
    const labelRows = container.querySelectorAll('.custom-field-label-row');
    expect(labelRows.length).toBeGreaterThanOrEqual(6);
    labelRows.forEach((row) => {
      const label = row.querySelector('label');
      const hint = row.querySelector('.field-help-hint');
      expect(label).not.toBeNull();
      expect(hint).not.toBeNull();
      expect(label?.parentElement).toBe(row);
      expect(hint?.parentElement).toBe(row);
    });
  });
});
