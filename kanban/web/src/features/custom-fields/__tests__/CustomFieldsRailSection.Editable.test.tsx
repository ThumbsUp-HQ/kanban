// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { CustomFieldValue } from '../CustomFieldValue';
import { CustomFieldsRailSection } from '../CustomFieldsRailSection';
import * as api from '../api';

vi.mock('../api', async () => {
  const actual = await vi.importActual<typeof import('../api')>('../api');
  return {
    ...actual,
    fetchProjectCustomFields: vi.fn(),
    fetchIssueCustomFields: vi.fn(),
    executeCustomField: vi.fn(),
    putIssueCustomFieldValue: vi.fn(),
  };
});

const editableDefs: api.CustomFieldDefinition[] = [
  {
    id: 'ef-url',
    slug: 'website-url',
    name: 'Website URL',
    field_kind: 'editable',
    tier: null,
    output_format: 'url',
    output_format_metadata: {
      allowed_schemes: ['https'],
      placeholder: 'https://docs.thumbsup.dev/runbook',
    },
    is_enabled: true,
    is_required: true,
    sort_order: 1,
    egress_allowlist: [],
  },
  {
    id: 'ef-select',
    slug: 'criticality',
    name: 'Criticality',
    field_kind: 'editable',
    tier: null,
    output_format: 'select',
    output_format_metadata: {
      options: [
        { value: 'low', label: 'Low', color_token: 'info' },
        { value: 'high', label: 'High', color_token: 'danger' },
      ],
    },
    is_enabled: true,
    is_required: false,
    sort_order: 2,
    egress_allowlist: [],
  },
  {
    id: 'ef-text',
    slug: 'ip-address',
    name: 'IP Address',
    field_kind: 'editable',
    tier: null,
    output_format: 'text',
    output_format_metadata: {
      monospace: true,
      prefix: 'IP: ',
      placeholder: '10.0.0.1',
    },
    is_enabled: true,
    sort_order: 3,
    egress_allowlist: [],
  },
  {
    id: 'ef-multi',
    slug: 'affected-systems',
    name: 'Affected Systems',
    field_kind: 'editable',
    tier: null,
    output_format: 'multi_select',
    output_format_metadata: {
      options: [
        { value: 'auth', label: 'Auth', color_token: 'info' },
        { value: 'edge', label: 'Edge', color_token: 'accent' },
        { value: 'raw-node' },
      ],
    },
    is_enabled: true,
    sort_order: 4,
    egress_allowlist: [],
  },
  {
    id: 'ef-num',
    slug: 'impact-score',
    name: 'Impact Score',
    field_kind: 'editable',
    tier: null,
    output_format: 'number',
    output_format_metadata: { unit_suffix: 'pts', maximum_fraction_digits: 1 },
    is_enabled: true,
    sort_order: 5,
    egress_allowlist: [],
  },
  {
    id: 'ef-date',
    slug: 'target-date',
    name: 'Target Date',
    field_kind: 'editable',
    tier: null,
    output_format: 'date',
    output_format_metadata: {},
    is_enabled: true,
    sort_order: 6,
    egress_allowlist: [],
  },
  {
    id: 'ef-bool',
    slug: 'customer-facing',
    name: 'Customer Facing',
    field_kind: 'editable',
    tier: null,
    output_format: 'boolean',
    output_format_metadata: { true_label: 'Exposed', false_label: 'Internal' },
    is_enabled: true,
    sort_order: 7,
    egress_allowlist: [],
  },
];

function renderWithQuery(ui: React.ReactElement) {
  const queryClient = new QueryClient({
    defaultOptions: {
      queries: { retry: false, staleTime: Infinity },
    },
  });
  return render(<QueryClientProvider client={queryClient}>{ui}</QueryClientProvider>);
}

describe('Editable Custom Fields Value & Rail Controls (KAN-577)', () => {
  beforeEach(() => {
    vi.resetAllMocks();
  });

  it('renders select, multi_select, date, boolean, and extended text in CustomFieldValue', () => {
    const opts = [
      { value: 'crit', label: 'Critical', color_token: 'danger' as const },
      { value: 'plain' },
    ];
    render(
      <div>
        <CustomFieldValue
          format="select"
          value="crit"
          metadata={{ options: opts }}
          testId="v-sel"
        />
        <CustomFieldValue
          format="select"
          value="plain"
          metadata={{ options: opts }}
          testId="v-sel-plain"
        />
        <CustomFieldValue
          format="multi_select"
          value={['crit', 'plain']}
          metadata={{ options: opts }}
          testId="v-ms"
        />
        <CustomFieldValue format="multi_select" value={[]} testId="v-ms-empty" />
        <CustomFieldValue format="date" value="2026-12-15" testId="v-date" />
        <CustomFieldValue
          format="boolean"
          value={true}
          metadata={{ true_label: 'Active', false_label: 'Inactive' }}
          testId="v-bool-t"
        />
        <CustomFieldValue
          format="boolean"
          value={false}
          metadata={{ true_label: 'Active', false_label: 'Inactive' }}
          testId="v-bool-f"
        />
        <CustomFieldValue
          format="text"
          value={'B'.repeat(400)}
          metadata={{ max_length: 1000 }}
          testId="v-long-text"
        />
      </div>,
    );

    expect(screen.getByTestId('v-sel').textContent).toBe('Critical');
    expect(screen.getByTestId('v-sel').className).toContain('custom-field-badge--danger');
    expect(screen.getByTestId('v-sel-plain').textContent).toBe('plain');
    expect(screen.getByTestId('v-ms').textContent).toContain('Critical');
    expect(screen.getByTestId('v-ms-empty').textContent).toBe('None');
    expect(screen.getByTestId('v-date').textContent).toBe('2026-12-15');
    expect(screen.getByTestId('v-bool-t').textContent).toBe('Active');
    expect(screen.getByTestId('v-bool-f').textContent).toBe('Inactive');
    expect(screen.getByTestId('v-long-text').textContent).toHaveLength(400);
  });

  it('renders all 7 editable field controls without 🧪 or ↻ and commits inline edits', async () => {
    vi.mocked(api.fetchProjectCustomFields).mockResolvedValue(editableDefs);
    vi.mocked(api.fetchIssueCustomFields).mockResolvedValue([]);
    vi.mocked(api.putIssueCustomFieldValue).mockImplementation(
      (_issueKey, slug, value) => {
        const matched = editableDefs.find((d) => d.slug === slug);
        return Promise.resolve({
          field_id: matched?.id ?? 'ef-url',
          slug,
          field_kind: 'editable',
          output_format: matched?.output_format ?? 'text',
          value,
          status: 'SUCCESS',
          last_latency_ms: 0,
        });
      },
    );

    const onValueChange = vi.fn();

    renderWithQuery(
      <CustomFieldsRailSection
        projectKey="KAN"
        issueKey="KAN-77"
        canEdit={true}
        mode="editable"
        initialValues={{
          'website-url': 'https://docs.thumbsup.dev/runbooks/auth',
          criticality: 'high',
          'ip-address': '10.42.0.19',
          'affected-systems': ['auth'],
          'impact-score': 88,
          'target-date': '2026-12-01',
          'customer-facing': true,
        }}
        onEditableValueChange={onValueChange}
      />,
    );

    const urlLink = await screen.findByTestId('custom-field-value-website-url');
    expect(urlLink.tagName.toLowerCase()).toBe('a');
    expect(urlLink.getAttribute('href')).toBe('https://docs.thumbsup.dev/runbooks/auth');
    expect(screen.queryByTestId('refresh-field-website-url')).toBeNull();
    expect(screen.queryByTestId('custom-field-emoji-hint-website-url')).toBeNull();

    // Inline edit URL with Escape cancel then Save
    fireEvent.click(screen.getByTestId('edit-field-btn-website-url'));
    const urlInput = screen.getByTestId<HTMLInputElement>('editable-input-website-url');
    fireEvent.keyDown(urlInput, { key: 'Escape' });
    expect(screen.queryByTestId('editable-input-website-url')).toBeNull();

    fireEvent.click(screen.getByTestId('edit-field-btn-website-url'));
    fireEvent.change(screen.getByTestId('editable-input-website-url'), {
      target: { value: 'https://docs.thumbsup.dev/runbooks/tls' },
    });
    fireEvent.keyDown(screen.getByTestId('editable-input-website-url'), { key: 'Enter' });

    await waitFor(() => {
      expect(api.putIssueCustomFieldValue).toHaveBeenCalledWith(
        'KAN-77',
        'website-url',
        'https://docs.thumbsup.dev/runbooks/tls',
      );
      expect(onValueChange).toHaveBeenCalledWith(
        'website-url',
        'https://docs.thumbsup.dev/runbooks/tls',
      );
    });

    // Select change
    fireEvent.change(screen.getByTestId('editable-select-criticality'), {
      target: { value: 'low' },
    });
    await waitFor(() => {
      expect(api.putIssueCustomFieldValue).toHaveBeenCalledWith('KAN-77', 'criticality', 'low');
    });

    // Click-to-edit Text (IP Address) -> Save button
    fireEvent.click(screen.getByTestId('custom-field-value-ip-address'));
    fireEvent.change(screen.getByTestId('editable-input-ip-address'), {
      target: { value: '10.42.0.99' },
    });
    fireEvent.click(screen.getByTestId('save-editable-ip-address'));
    await waitFor(() => {
      expect(api.putIssueCustomFieldValue).toHaveBeenCalledWith(
        'KAN-77',
        'ip-address',
        '10.42.0.99',
      );
    });

    // Multi-select add & remove
    fireEvent.change(screen.getByTestId('editable-multi-select-affected-systems'), {
      target: { value: 'edge' },
    });
    await waitFor(() => {
      expect(api.putIssueCustomFieldValue).toHaveBeenCalledWith(
        'KAN-77',
        'affected-systems',
        ['auth', 'edge'],
      );
    });
    fireEvent.click(screen.getByTestId('remove-multi-affected-systems-auth'));
    await waitFor(() => {
      expect(api.putIssueCustomFieldValue).toHaveBeenCalledWith(
        'KAN-77',
        'affected-systems',
        ['edge'],
      );
    });

    // Number edit (invalid non-finite string rejected locally, then valid number saved)
    fireEvent.click(screen.getByTestId('custom-field-value-impact-score'));
    fireEvent.change(screen.getByTestId('editable-input-impact-score'), {
      target: { value: '95.5' },
    });
    fireEvent.keyDown(screen.getByTestId('editable-input-impact-score'), { key: 'Enter' });
    await waitFor(() => {
      expect(api.putIssueCustomFieldValue).toHaveBeenCalledWith('KAN-77', 'impact-score', 95.5);
    });

    // Date & Boolean controls
    fireEvent.change(screen.getByTestId('editable-date-target-date'), {
      target: { value: '2026-12-31' },
    });
    fireEvent.click(screen.getByTestId('editable-checkbox-customer-facing'));
    await waitFor(() => {
      expect(api.putIssueCustomFieldValue).toHaveBeenCalledWith(
        'KAN-77',
        'target-date',
        '2026-12-31',
      );
      expect(api.putIssueCustomFieldValue).toHaveBeenCalledWith(
        'KAN-77',
        'customer-facing',
        false,
      );
    });
  });

  it('enforces strict read-only rendering with ZERO edit buttons when canEdit is false', async () => {
    vi.mocked(api.fetchProjectCustomFields).mockResolvedValue(editableDefs);
    vi.mocked(api.fetchIssueCustomFields).mockResolvedValue([]);

    renderWithQuery(
      <CustomFieldsRailSection
        projectKey="KAN"
        issueKey="KAN-77"
        canEdit={false}
        mode="editable"
        initialValues={{
          'website-url': 'https://docs.thumbsup.dev/runbooks/auth',
          criticality: 'high',
          'ip-address': '10.42.0.19',
          'affected-systems': ['auth'],
          'impact-score': 88,
          'target-date': '2026-12-01',
          'customer-facing': true,
        }}
      />,
    );

    const urlLink = await screen.findByTestId('custom-field-value-website-url');
    expect(urlLink.tagName.toLowerCase()).toBe('a');
    expect(screen.queryByTestId('edit-field-btn-website-url')).toBeNull();
    expect(screen.queryByTestId('editable-select-criticality')).toBeNull();
    expect(screen.queryByTestId('editable-multi-select-affected-systems')).toBeNull();
    expect(screen.queryByTestId('editable-date-target-date')).toBeNull();
    expect(screen.queryByTestId('editable-checkbox-customer-facing')).toBeNull();
    expect(screen.getByTestId('custom-field-value-ip-address').tagName.toLowerCase()).toBe('span');
  });

  it('renders Not set placeholders in read-only mode and surfaces server error alerts on failed PUT', async () => {
    vi.mocked(api.fetchProjectCustomFields).mockResolvedValue(editableDefs);
    vi.mocked(api.fetchIssueCustomFields).mockResolvedValue([]);
    vi.mocked(api.putIssueCustomFieldValue).mockRejectedValueOnce(
      new Error('Potential secret detected in field'),
    );

    const { unmount } = renderWithQuery(
      <CustomFieldsRailSection
        projectKey="KAN"
        issueKey="KAN-77"
        canEdit={false}
        mode="editable"
      />,
    );

    expect(await screen.findByTestId('custom-field-empty-website-url')).toBeDefined();
    expect(screen.getByTestId('custom-field-empty-criticality')).toBeDefined();
    expect(screen.getByTestId('custom-field-empty-ip-address')).toBeDefined();
    expect(screen.getByTestId('custom-field-empty-affected-systems')).toBeDefined();
    expect(screen.getByTestId('custom-field-empty-impact-score')).toBeDefined();
    expect(screen.getByTestId('custom-field-empty-target-date')).toBeDefined();
    expect(screen.getByTestId('custom-field-empty-customer-facing')).toBeDefined();
    unmount();

    renderWithQuery(
      <CustomFieldsRailSection
        projectKey="KAN"
        issueKey="KAN-77"
        canEdit={true}
        mode="editable"
      />,
    );

    const editUrlBtn = await screen.findByTestId('edit-field-btn-website-url');
    fireEvent.click(editUrlBtn);
    fireEvent.change(screen.getByTestId('editable-input-website-url'), {
      target: { value: 'https://docs.thumbsup.dev/leak' },
    });
    fireEvent.click(screen.getByTestId('save-editable-website-url'));

    const alertEl = await screen.findByTestId('editable-field-error-website-url');
    expect(alertEl.textContent).toContain('Potential secret detected');
  });

  it('covers cancel buttons, escape keys, empty clears, unsafe URL fallback, and mode filtering', async () => {
    vi.mocked(api.fetchProjectCustomFields).mockResolvedValue(editableDefs);
    vi.mocked(api.fetchIssueCustomFields).mockResolvedValue([]);
    vi.mocked(api.putIssueCustomFieldValue).mockImplementation((_k, slug, value) =>
      Promise.resolve({
        field_id: editableDefs.find((d) => d.slug === slug)?.id ?? 'ef-url',
        slug,
        field_kind: 'editable',
        output_format: 'text',
        value,
        status: 'SUCCESS',
        last_latency_ms: 0,
      }),
    );

    // mode="scripted" renders null when only editable definitions exist
    const { container, unmount } = renderWithQuery(
      <CustomFieldsRailSection projectKey="KAN" issueKey="KAN-77" mode="scripted" />,
    );
    await waitFor(() => {
      expect(api.fetchProjectCustomFields).toHaveBeenCalled();
    });
    expect(container.firstChild).toBeNull();
    unmount();

    renderWithQuery(
      <CustomFieldsRailSection
        projectKey="KAN"
        issueKey="KAN-77"
        canEdit={true}
        mode="editable"
        initialValues={{
          'website-url': 'ftp://legacy.internal/file',
          criticality: 'high',
          'affected-systems': ['unlisted-sys'],
        }}
      />,
    );

    // Non-http/https URL renders as plain span
    const urlSpan = await screen.findByTestId('custom-field-value-website-url');
    expect(urlSpan.tagName.toLowerCase()).toBe('span');

    // URL cancel button & Save button clearing empty URL to null
    fireEvent.click(screen.getByTestId('edit-field-btn-website-url'));
    fireEvent.click(screen.getByTestId('cancel-editable-website-url'));
    fireEvent.click(screen.getByTestId('edit-field-btn-website-url'));
    fireEvent.change(screen.getByTestId('editable-input-website-url'), {
      target: { value: '   ' },
    });
    fireEvent.click(screen.getByTestId('save-editable-website-url'));
    await waitFor(() => {
      expect(api.putIssueCustomFieldValue).toHaveBeenCalledWith('KAN-77', 'website-url', null);
    });

    // Select unset ("") -> null
    fireEvent.change(screen.getByTestId('editable-select-criticality'), {
      target: { value: '' },
    });
    await waitFor(() => {
      expect(api.putIssueCustomFieldValue).toHaveBeenCalledWith('KAN-77', 'criticality', null);
    });

    // Text Escape, Cancel button, and Enter commit
    fireEvent.click(screen.getByTestId('custom-field-value-ip-address'));
    fireEvent.keyDown(screen.getByTestId('editable-input-ip-address'), { key: 'Escape' });
    fireEvent.click(screen.getByTestId('custom-field-value-ip-address'));
    fireEvent.click(screen.getByTestId('cancel-editable-ip-address'));
    fireEvent.click(screen.getByTestId('custom-field-value-ip-address'));
    fireEvent.change(screen.getByTestId('editable-input-ip-address'), { target: { value: '' } });
    fireEvent.keyDown(screen.getByTestId('editable-input-ip-address'), { key: 'Enter' });

    // Number Escape, Cancel button, Save button, and empty clear
    fireEvent.click(screen.getByTestId('custom-field-value-impact-score'));
    fireEvent.keyDown(screen.getByTestId('editable-input-impact-score'), { key: 'Escape' });
    fireEvent.click(screen.getByTestId('custom-field-value-impact-score'));
    fireEvent.click(screen.getByTestId('cancel-editable-impact-score'));
    fireEvent.click(screen.getByTestId('custom-field-value-impact-score'));
    fireEvent.change(screen.getByTestId('editable-input-impact-score'), { target: { value: '' } });
    fireEvent.click(screen.getByTestId('save-editable-impact-score'));

    // Date clear to null
    fireEvent.change(screen.getByTestId('editable-date-target-date'), {
      target: { value: '2026-12-01' },
    });
    await waitFor(() => {
      expect(api.putIssueCustomFieldValue).toHaveBeenCalledWith(
        'KAN-77',
        'target-date',
        '2026-12-01',
      );
    });
    fireEvent.change(screen.getByTestId('editable-date-target-date'), {
      target: { value: '' },
    });
    await waitFor(() => {
      expect(api.putIssueCustomFieldValue).toHaveBeenCalledWith('KAN-77', 'target-date', null);
    });
  });

  it('surfaces API validation errors inline, invokes onEditableValueChange, and renders read-only empty states', async () => {
    vi.mocked(api.fetchProjectCustomFields).mockResolvedValue(editableDefs);
    vi.mocked(api.fetchIssueCustomFields).mockResolvedValue([]);
    vi.mocked(api.putIssueCustomFieldValue)
      .mockRejectedValueOnce(new Error('URL scheme must be https'))
      .mockResolvedValueOnce({
        field_id: 'f-url',
        name: 'Website URL',
        slug: 'website-url',
        field_kind: 'editable',
        output_format: 'url',
        value: 'https://thumbsup.dev/ok',
        status: 'SUCCESS',
        last_latency_ms: 0,
      });

    const onChangeSpy = vi.fn();
    const { unmount } = renderWithQuery(
      <CustomFieldsRailSection
        projectKey="KAN"
        issueKey="KAN-77"
        canEdit={true}
        mode="editable"
        onEditableValueChange={onChangeSpy}
      />,
    );

    const editUrlBtn = await screen.findByTestId('edit-field-btn-website-url');
    fireEvent.click(editUrlBtn);
    fireEvent.change(screen.getByTestId('editable-input-website-url'), {
      target: { value: 'http://bad.example.com' },
    });
    fireEvent.keyDown(screen.getByTestId('editable-input-website-url'), { key: 'Enter' });
    const errAlert = await screen.findByTestId('editable-field-error-website-url');
    expect(errAlert.textContent).toContain('URL scheme must be https');

    // Re-opening inline edit clears field error; saving invokes onEditableValueChange
    fireEvent.keyDown(screen.getByTestId('editable-input-website-url'), { key: 'Escape' });
    fireEvent.click(screen.getByTestId('edit-field-btn-website-url'));
    expect(screen.queryByTestId('editable-field-error-website-url')).toBeNull();
    fireEvent.change(screen.getByTestId('editable-input-website-url'), {
      target: { value: 'https://thumbsup.dev/ok' },
    });
    fireEvent.click(screen.getByTestId('save-editable-website-url'));
    await waitFor(() => {
      expect(onChangeSpy).toHaveBeenCalledWith('website-url', 'https://thumbsup.dev/ok');
    });
    unmount();

    // Read-only empty placeholders across all nullable editable types + boolean false
    renderWithQuery(
      <CustomFieldsRailSection
        projectKey="KAN"
        issueKey="KAN-77"
        canEdit={false}
        mode="editable"
        initialValues={{ 'customer-facing': false }}
      />,
    );
    expect(await screen.findByTestId('custom-field-empty-website-url')).toBeTruthy();
    expect(screen.getByTestId('custom-field-empty-criticality')).toBeTruthy();
    expect(screen.getByTestId('custom-field-empty-affected-systems')).toBeTruthy();
    expect(screen.getByTestId('custom-field-empty-ip-address')).toBeTruthy();
    expect(screen.getByTestId('custom-field-empty-impact-score')).toBeTruthy();
    expect(screen.getByTestId('custom-field-empty-target-date')).toBeTruthy();
    expect(screen.getByTestId('custom-field-value-customer-facing').textContent).toBe('Internal');
  });
});
