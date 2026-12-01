// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router';
import { CustomFieldDefinitionEditor } from '../CustomFieldDefinitionEditor';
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
  };
});

function renderEditor() {
  const queryClient = new QueryClient({
    defaultOptions: {
      queries: { retry: false, staleTime: Infinity },
    },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter>
        <CustomFieldDefinitionEditor projectKey="KAN" isAdmin={true} />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('CustomFieldDefinitionEditor Editable Mode (KAN-577)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('toggles Field Mode to Editable Value, hides sandbox/script panels, configures all 7 types, and submits', async () => {
    const createdDef: api.CustomFieldDefinition = {
      id: 'ef-created',
      slug: 'criticality',
      name: 'Criticality',
      field_kind: 'editable',
      tier: null,
      output_format: 'select',
      output_format_metadata: {},
      script_source: null,
      egress_allowlist: [],
      is_enabled: true,
      is_required: true,
      show_in_create_modal: true,
      sort_order: 2,
    };
    vi.mocked(api.fetchProjectCustomFields)
      .mockResolvedValueOnce([])
      .mockResolvedValue([createdDef]);
    vi.mocked(api.createCustomField).mockImplementation((_proj, payload) =>
      Promise.resolve({
        ...createdDef,
        slug: payload.slug,
        name: payload.name,
        output_format: payload.output_format,
        output_format_metadata: payload.output_format_metadata ?? {},
        is_required: payload.is_required,
        show_in_create_modal: payload.show_in_create_modal,
        sort_order: payload.sort_order,
      }),
    );

    renderEditor();

    await screen.findByTestId('field-mode-selector');
    fireEvent.click(screen.getByTestId('field-mode-editable'));

    // Scripted-only controls are unmounted in editable mode
    expect(screen.queryByTestId('custom-fields-starter-toolkit')).toBeNull();
    expect(screen.queryByTestId('custom-fields-tabs-bar')).toBeNull();
    expect(screen.queryByTestId('script-source-textarea')).toBeNull();
    expect(screen.queryByTestId('custom-field-test-panel')).toBeNull();

    // Text type settings
    const typeSelect = screen.getByTestId<HTMLSelectElement>('editable-field-type-select');
    expect(typeSelect.value).toBe('text');
    fireEvent.change(screen.getByTestId('editable-text-placeholder'), {
      target: { value: '10.42.0.19' },
    });
    fireEvent.change(screen.getByTestId('editable-text-max-length'), {
      target: { value: '64' },
    });
    fireEvent.change(screen.getByTestId('editable-text-pattern'), {
      target: { value: '^[0-9.]+$' },
    });
    fireEvent.click(screen.getByTestId('editable-text-monospace'));

    // URL type settings
    fireEvent.change(typeSelect, { target: { value: 'url' } });
    fireEvent.change(screen.getByTestId('editable-url-schemes-select'), {
      target: { value: 'https_http' },
    });
    fireEvent.change(screen.getByTestId('editable-url-placeholder'), {
      target: { value: 'https://docs.thumbsup.dev' },
    });
    fireEvent.change(screen.getByTestId('editable-url-host-suffixes'), {
      target: { value: 'thumbsup.dev, github.com' },
    });

    // Number type settings
    fireEvent.change(typeSelect, { target: { value: 'number' } });
    fireEvent.change(screen.getByTestId('editable-number-min'), { target: { value: '0' } });
    fireEvent.change(screen.getByTestId('editable-number-max'), { target: { value: '100' } });
    fireEvent.change(screen.getByTestId('editable-number-decimals'), { target: { value: '1' } });
    fireEvent.change(screen.getByTestId('editable-number-unit'), { target: { value: 'pts' } });

    // Date & Boolean type settings
    fireEvent.change(typeSelect, { target: { value: 'date' } });
    fireEvent.change(screen.getByTestId('editable-date-min'), {
      target: { value: '2026-01-01' },
    });
    fireEvent.change(screen.getByTestId('editable-date-max'), {
      target: { value: '2026-12-31' },
    });

    fireEvent.change(typeSelect, { target: { value: 'boolean' } });
    fireEvent.change(screen.getByTestId('editable-bool-true-label'), {
      target: { value: 'Active' },
    });
    fireEvent.change(screen.getByTestId('editable-bool-false-label'), {
      target: { value: 'Inactive' },
    });

    // Multi-Select & Select options builder
    fireEvent.change(typeSelect, { target: { value: 'multi_select' } });
    fireEvent.change(screen.getByTestId('editable-multi-max-selections'), {
      target: { value: '5' },
    });

    fireEvent.change(typeSelect, { target: { value: 'select' } });
    fireEvent.click(screen.getByTestId('add-select-option-btn'));
    fireEvent.change(screen.getByTestId('select-option-value-3'), {
      target: { value: 'critical' },
    });
    fireEvent.change(screen.getByTestId('select-option-label-3'), {
      target: { value: 'Critical' },
    });
    fireEvent.change(screen.getByTestId('select-option-color-3'), {
      target: { value: 'danger' },
    });
    fireEvent.click(screen.getByTestId('remove-select-option-0'));

    // Toggle Required, Show in Create Modal, and Sort Order
    fireEvent.click(screen.getByTestId('field-is-required-checkbox'));
    fireEvent.change(screen.getByTestId('field-sort-order-input'), {
      target: { value: '2' },
    });

    fireEvent.change(screen.getByTestId('field-name-input'), {
      target: { value: 'Criticality' },
    });
    fireEvent.change(screen.getByTestId('field-slug-input'), {
      target: { value: 'criticality' },
    });

    fireEvent.click(screen.getByTestId('save-definition-btn'));

    await waitFor(() => {
      expect(api.createCustomField).toHaveBeenCalledWith(
        'KAN',
        expect.objectContaining({
          slug: 'criticality',
          name: 'Criticality',
          field_kind: 'editable',
          tier: null,
          script_source: null,
          output_format: 'select',
          is_required: true,
          show_in_create_modal: true,
          sort_order: 2,
        }),
      );
    });

    // Update the newly selected editable definition
    vi.mocked(api.updateCustomField).mockResolvedValueOnce({
      id: 'ef-created',
      slug: 'criticality',
      name: 'Issue Criticality',
      field_kind: 'editable',
      tier: null,
      output_format: 'select',
      output_format_metadata: {},
      egress_allowlist: [],
      is_enabled: true,
      is_required: true,
      show_in_create_modal: false,
      sort_order: 5,
    });

    fireEvent.change(screen.getByTestId('field-name-input'), {
      target: { value: 'Issue Criticality' },
    });
    fireEvent.click(screen.getByTestId('field-show-in-create-modal-checkbox'));
    fireEvent.click(screen.getByTestId('save-definition-btn'));

    await waitFor(() => {
      expect(api.updateCustomField).toHaveBeenCalledWith(
        'KAN',
        'ef-created',
        expect.objectContaining({
          name: 'Issue Criticality',
          show_in_create_modal: false,
        }),
      );
    });
  });

  it('switches cleanly back from Editable Value to Scripted / Computed when creating a new field', async () => {
    vi.mocked(api.fetchProjectCustomFields).mockResolvedValue([]);
    renderEditor();

    await screen.findByTestId('field-mode-editable');
    fireEvent.click(screen.getByTestId('field-mode-editable'));
    fireEvent.change(screen.getByTestId('editable-field-type-select'), {
      target: { value: 'select' },
    });

    fireEvent.click(screen.getByTestId('field-mode-scripted'));
    expect(screen.getByTestId<HTMLSelectElement>('output-format-select').value).toBe('text');
    expect(screen.getByTestId('script-source-textarea')).toBeDefined();
  });
});
