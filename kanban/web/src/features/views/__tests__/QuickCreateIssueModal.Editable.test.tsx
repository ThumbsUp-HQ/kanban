// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QuickCreateIssueModal } from '../QuickCreateIssueModal';
import { getDrafts } from '../../drafts/draftsStore';
import type { CustomFieldDefinition } from '../../custom-fields/api';
import type { IssueItem } from '../viewsApi';

const modalDefs: CustomFieldDefinition[] = [
  {
    id: 'cf-url',
    slug: 'website-url',
    name: 'Website URL',
    field_kind: 'editable',
    output_format: 'url',
    output_format_metadata: { placeholder: 'https://docs.thumbsup.dev' },
    egress_allowlist: [],
    is_enabled: true,
    is_required: true,
    show_in_create_modal: true,
    sort_order: 1,
  },
  {
    id: 'cf-crit',
    slug: 'criticality',
    name: 'Criticality',
    field_kind: 'editable',
    output_format: 'select',
    output_format_metadata: {
      options: [
        { value: 'low', label: 'Low' },
        { value: 'critical', label: 'Critical' },
      ],
    },
    egress_allowlist: [],
    is_enabled: true,
    is_required: true,
    show_in_create_modal: true,
    sort_order: 2,
  },
  {
    id: 'cf-ip',
    slug: 'ip-address',
    name: 'IP Address',
    field_kind: 'editable',
    output_format: 'text',
    output_format_metadata: { monospace: true },
    egress_allowlist: [],
    is_enabled: true,
    is_required: false,
    show_in_create_modal: true,
    sort_order: 3,
  },
  {
    id: 'cf-num',
    slug: 'impact-score',
    name: 'Impact Score',
    field_kind: 'editable',
    output_format: 'number',
    output_format_metadata: {},
    egress_allowlist: [],
    is_enabled: true,
    is_required: false,
    show_in_create_modal: true,
    sort_order: 4,
  },
  {
    id: 'cf-ms',
    slug: 'tags',
    name: 'System Tags',
    field_kind: 'editable',
    output_format: 'multi_select',
    output_format_metadata: {
      options: [
        { value: 'auth', label: 'Auth' },
        { value: 'api', label: 'API' },
      ],
    },
    egress_allowlist: [],
    is_enabled: true,
    is_required: false,
    show_in_create_modal: true,
    sort_order: 5,
  },
  {
    id: 'cf-date',
    slug: 'go-live',
    name: 'Go Live Date',
    field_kind: 'editable',
    output_format: 'date',
    output_format_metadata: {},
    egress_allowlist: [],
    is_enabled: true,
    is_required: false,
    show_in_create_modal: true,
    sort_order: 6,
  },
  {
    id: 'cf-bool',
    slug: 'customer-facing',
    name: 'Customer Facing',
    field_kind: 'editable',
    output_format: 'boolean',
    output_format_metadata: { true_label: 'Yes' },
    egress_allowlist: [],
    is_enabled: true,
    is_required: false,
    show_in_create_modal: true,
    sort_order: 7,
  },
];

describe('QuickCreateIssueModal Editable Custom Fields (KAN-577)', () => {
  beforeEach(() => {
    localStorage.clear();
  });

  it('renders required fields below State/Priority, optional fields in Advanced, enforces required check, and passes custom_fields on create & draft', async () => {
    const handleCreate = vi.fn().mockReturnValue({ key: 'KAN-577' });

    render(
      <QuickCreateIssueModal
        isOpen={true}
        onClose={vi.fn()}
        onCreate={handleCreate}
        projectKey="KAN"
        customFieldDefinitions={modalDefs}
      />,
    );

    expect(screen.getByTestId('quick-create-required-custom-fields')).toBeDefined();
    expect(screen.getByTestId('quick-create-optional-custom-fields')).toBeDefined();

    // Missing required field blocks submit with inline error
    fireEvent.change(screen.getByLabelText(/summary/i), {
      target: { value: 'New Incident Ticket' },
    });
    fireEvent.click(screen.getByTestId('quick-create-submit-btn'));
    expect(handleCreate).not.toHaveBeenCalled();
    expect(screen.getByTestId('quick-create-error').textContent).toContain('Website URL');

    // Fill required and optional custom fields across all 7 types
    fireEvent.change(screen.getByTestId('quick-create-cf-website-url'), {
      target: { value: 'https://docs.thumbsup.dev/runbooks/auth' },
    });
    fireEvent.change(screen.getByTestId('quick-create-cf-criticality'), {
      target: { value: 'critical' },
    });
    fireEvent.change(screen.getByTestId('quick-create-cf-ip-address'), {
      target: { value: '10.42.0.19' },
    });
    fireEvent.change(screen.getByTestId('quick-create-cf-impact-score'), {
      target: { value: '91.5' },
    });
    fireEvent.click(screen.getByTestId('quick-create-cf-tags-auth'));
    fireEvent.change(screen.getByTestId('quick-create-cf-go-live'), {
      target: { value: '2026-12-20' },
    });
    fireEvent.click(screen.getByTestId('quick-create-cf-customer-facing'));

    fireEvent.click(screen.getByTestId('quick-create-submit-btn'));

    await waitFor(() => {
      expect(handleCreate).toHaveBeenCalledTimes(1);
    });
    const created = handleCreate.mock.calls[0]?.[0] as Partial<IssueItem> | undefined;
    expect(created?.custom_fields).toEqual({
      'website-url': 'https://docs.thumbsup.dev/runbooks/auth',
      criticality: 'critical',
      'ip-address': '10.42.0.19',
      'impact-score': 91.5,
      tags: ['auth'],
      'go-live': '2026-12-20',
      'customer-facing': true,
    });

    // Create Another -> Save Draft with customFields
    fireEvent.click(screen.getByTestId('post-create-another-btn'));
    fireEvent.change(screen.getByLabelText(/summary/i), {
      target: { value: 'Saved Custom Draft' },
    });
    fireEvent.change(screen.getByTestId('quick-create-cf-ip-address'), {
      target: { value: '192.0.2.10' },
    });
    fireEvent.click(screen.getByTestId('quick-create-draft-checkbox'));
    fireEvent.click(screen.getByTestId('quick-create-submit-btn'));

    const drafts = getDrafts();
    expect(drafts[0]?.customFields).toEqual({ 'ip-address': '192.0.2.10' });
  });

  it('auto-fetches project custom fields when prop omitted and validates required number/multi_select/boolean', async () => {
    const origFetch = globalThis.fetch;
    try {
      const reqDefs: CustomFieldDefinition[] = [
        {
          id: 'req-num',
          slug: 'req-score',
          name: 'Required Score',
          field_kind: 'editable',
          output_format: 'number',
          output_format_metadata: {},
          egress_allowlist: [],
          is_enabled: true,
          is_required: true,
          show_in_create_modal: true,
          sort_order: 1,
        },
        {
          id: 'req-ms',
          slug: 'req-tags',
          name: 'Required Tags',
          field_kind: 'editable',
          output_format: 'multi_select',
          output_format_metadata: { options: [{ value: 'sec' }] },
          egress_allowlist: [],
          is_enabled: true,
          is_required: true,
          show_in_create_modal: true,
          sort_order: 2,
        },
        {
          id: 'req-bool',
          slug: 'req-flag',
          name: 'Required Flag',
          field_kind: 'editable',
          output_format: 'boolean',
          output_format_metadata: {},
          egress_allowlist: [],
          is_enabled: true,
          is_required: true,
          show_in_create_modal: true,
          sort_order: 3,
        },
      ];

      globalThis.fetch = vi.fn().mockResolvedValue({
        ok: true,
        json: () => Promise.resolve(reqDefs),
      });

      const handleCreate = vi.fn().mockReturnValue({ key: 'KAN-578' });
      render(
        <QuickCreateIssueModal
          isOpen={true}
          onClose={vi.fn()}
          onCreate={handleCreate}
          projectKey="KAN"
        />,
      );

      await screen.findByTestId('quick-create-cf-req-score');
      fireEvent.change(screen.getByLabelText(/summary/i), { target: { value: 'Req Check' } });

      // Missing required number
      fireEvent.click(screen.getByTestId('quick-create-submit-btn'));
      expect(screen.getByTestId('quick-create-error').textContent).toContain('Required Score');

      // Fill number, still missing required multi_select
      fireEvent.change(screen.getByTestId('quick-create-cf-req-score'), {
        target: { value: '10' },
      });
      fireEvent.click(screen.getByTestId('quick-create-submit-btn'));
      expect(screen.getByTestId('quick-create-error').textContent).toContain('Required Tags');

      // Select then unselect multi_select checkbox, then re-select and submit
      fireEvent.click(screen.getByTestId('quick-create-cf-req-tags-sec'));
      fireEvent.click(screen.getByTestId('quick-create-cf-req-tags-sec'));
      fireEvent.click(screen.getByTestId('quick-create-cf-req-tags-sec'));
      fireEvent.click(screen.getByTestId('quick-create-submit-btn'));

      await waitFor(() => {
        expect(handleCreate).toHaveBeenCalledWith(
          expect.objectContaining({
            custom_fields: {
              'req-score': 10,
              'req-tags': ['sec'],
              'req-flag': false,
            },
          }),
        );
      });
    } finally {
      globalThis.fetch = origFetch;
    }
  });
});
