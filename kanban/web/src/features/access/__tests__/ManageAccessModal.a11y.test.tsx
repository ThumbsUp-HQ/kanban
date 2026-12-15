// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.
/**
 * Accessibility and reliability verification suite for KAN-849 (S1082, S5852, S5868, S1751).
 */

import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router';

import { ManageAccessModal } from '../ManageAccessModal';
import type { AccessManifest } from '../types';
import { PlaneImportStudio } from '../../admin-imports/PlaneImportStudio';
import { CsvImportExportModal } from '../../views/CsvImportExportModal';
import { CustomFieldDefinitionEditor } from '../../custom-fields/CustomFieldDefinitionEditor';
import * as customFieldsApi from '../../custom-fields/api';
import { OutlineAndVersionsRail } from '../../docs/OutlineAndVersionsRail';
import * as docsApi from '../../docs/docsApi';
import { HardWipOverrideModal } from '../../board/HardWipOverrideModal';
import { YourWorkView } from '../../your-work/YourWorkView';
import { hasZeroScaleTransform, pruneHiddenDom } from '../../../editor/clipboard/hiddenDomPruner';
import { stripLeadingThumb } from '../../../app/documentTitle';
import {
  MAX_MERMAID_CACHE_ENTRIES,
  MermaidWorkerClient,
} from '../../../editor/mermaid/mermaidClient';
import { apiFetch } from '../../../api/client';

vi.mock('../../../api/client', async () => {
  const actual = await vi.importActual<typeof import('../../../api/client')>('../../../api/client');
  return {
    ...actual,
    apiFetch: vi.fn(),
    getCsrfToken: vi.fn(() => 'test-csrf-token'),
  };
});

vi.mock('../../custom-fields/api', async () => {
  const actual = await vi.importActual<typeof import('../../custom-fields/api')>(
    '../../custom-fields/api',
  );
  return {
    ...actual,
    fetchProjectCustomFields: vi.fn(),
    fetchFieldApprovals: vi.fn().mockResolvedValue([]),
  };
});

const mockManifest: AccessManifest = {
  pill_label: 'Project + 1',
  explicit_grant_count: 1,
  inherited_scope: {
    kind: 'project',
    scope_label: 'Project: KAN',
    workspace_id: 'ws-1',
    workspace_name: 'Engineering',
    project_id: 'proj-1',
    project_key: 'KAN',
    project_name: 'Platform Core',
  },
  users: [],
  groups: [],
  agents: [],
  deny_overrides: [],
  redacted_entries: [],
  redacted_count: 0,
  caller_capabilities: ['VIEW', 'SHARE', 'ADMIN'],
  canonical_key: 'KAN-220',
  object_type: 'issue',
};

function makeQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: { retry: false, gcTime: 0 },
      mutations: { retry: false },
    },
  });
}

describe('KAN-849 Keyboard A11y & Security/Reliability Regressions', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    class MockIntersectionObserver {
      public observe = vi.fn();
      public unobserve = vi.fn();
      public disconnect = vi.fn();
    }
    window.IntersectionObserver =
      MockIntersectionObserver as unknown as typeof IntersectionObserver;
  });

  it('activates ManageAccessModal principal role=option via Enter and Space keys', async () => {
    const mockApiFetch = vi.mocked(apiFetch);
    mockApiFetch.mockImplementation((_method, url) => {
      if (url.includes('/principals')) {
        return Promise.resolve([
          {
            id: 'usr-alice',
            display_name: 'Alice Dev',
            handle: '@alice',
            principal_type: 'USER',
          },
          {
            id: 'usr-bob',
            display_name: 'Bob Ops',
            handle: '@bob',
            principal_type: 'USER',
          },
        ]);
      }
      return Promise.resolve([]);
    });

    const qc = makeQueryClient();
    render(
      <QueryClientProvider client={qc}>
        <ManageAccessModal
          objectId="obj-1"
          canonicalKey="KAN-220"
          isOpen={true}
          onClose={vi.fn()}
          manifest={mockManifest}
        />
      </QueryClientProvider>,
    );

    const searchInput = screen.getByTestId('principal-search-input');
    fireEvent.change(searchInput, { target: { value: 'alice' } });

    const aliceOption = await screen.findByTestId('principal-option-usr-alice');
    expect(aliceOption.getAttribute('role')).toBe('option');
    expect(aliceOption.getAttribute('tabindex')).toBe('0');

    fireEvent.keyDown(aliceOption, { key: 'Enter' });
    expect(screen.getByTestId('selected-principal-form')).toBeDefined();

    const bobOption = await screen.findByTestId('principal-option-usr-bob');
    fireEvent.keyDown(bobOption, { key: ' ' });
    expect(bobOption.getAttribute('aria-selected')).toBe('true');
  });

  it('activates PlaneImportStudio and CsvImportExportModal dropzones via Enter and Space', () => {
    const inputClickSpy = vi
      .spyOn(HTMLInputElement.prototype, 'click')
      .mockImplementation(() => undefined);

    const { unmount: unmountPlane } = render(
      <MemoryRouter>
        <PlaneImportStudio />
      </MemoryRouter>,
    );
    const planeDropzone = screen.getByTestId('dropzone-area');
    expect(planeDropzone.getAttribute('role')).toBe('button');
    expect(planeDropzone.getAttribute('tabindex')).toBe('0');
    fireEvent.keyDown(planeDropzone, { key: 'Enter' });
    fireEvent.keyDown(planeDropzone, { key: ' ' });
    expect(inputClickSpy).toHaveBeenCalledTimes(2);
    unmountPlane();

    render(
      <CsvImportExportModal
        isOpen={true}
        onClose={vi.fn()}
        projectKey="KAN"
        workspaceScope="kanban"
        activeFilters={{}}
        searchQuery=""
        initialTab="import"
        onImportSuccess={vi.fn()}
      />,
    );
    const csvDropzone = screen.getByRole('button', { name: /Choose CSV or ZIP file to import/i });
    expect(csvDropzone.getAttribute('tabindex')).toBe('0');
    fireEvent.keyDown(csvDropzone, { key: 'Enter' });
    fireEvent.keyDown(csvDropzone, { key: ' ' });
    expect(inputClickSpy).toHaveBeenCalledTimes(4);
    inputClickSpy.mockRestore();
  });

  it('activates CustomFieldDefinitionEditor items and OutlineAndVersionsRail options via keyboard', async () => {
    vi.mocked(customFieldsApi.fetchProjectCustomFields).mockResolvedValue([
      {
        id: 'cf-1',
        slug: 'risk-score',
        name: 'Risk Score',
        tier: 'wasm',
        output_format: 'text',
        output_format_metadata: {},
        script_source: 'scalar: "Low"',
        target_scope: 'PROJECT',
        credential_mode: 'INVOKING_USER',
        egress_allowlist: [],
        manifest_sha256: 'a'.repeat(64),
        is_enabled: true,
        approval_status: 'APPROVED',
      },
      {
        id: 'cf-2',
        slug: 'owner-team',
        name: 'Owner Team',
        tier: 'wasm',
        output_format: 'text',
        output_format_metadata: {},
        script_source: 'scalar: "Core"',
        target_scope: 'PROJECT',
        credential_mode: 'INVOKING_USER',
        egress_allowlist: [],
        manifest_sha256: 'b'.repeat(64),
        is_enabled: true,
        approval_status: 'APPROVED',
      },
    ]);

    const qc = makeQueryClient();
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter>
          <CustomFieldDefinitionEditor projectKey="KAN" isAdmin={true} />
        </MemoryRouter>
      </QueryClientProvider>,
    );

    const field2 = await screen.findByTestId('field-item-owner-team');
    expect(field2.getAttribute('role')).toBe('option');
    fireEvent.keyDown(field2, { key: 'Enter' });
    expect(field2.getAttribute('aria-selected')).toBe('true');

    vi.spyOn(docsApi, 'fetchPageVersions').mockResolvedValue([
      {
        page_id: 'page-1',
        version_seq: 2,
        title: 'Doc Page',
        body_markdown: '# V2',
        body_sha256: 'c'.repeat(40),
        created_by_id: 'alice',
        created_at: '2026-12-01T00:00:00Z',
      },
    ]);
    vi.spyOn(docsApi, 'fetchProjectIssues').mockResolvedValue([
      { id: 'iss-1', key: 'KAN-1', title: 'Issue One' },
    ]);

    render(
      <QueryClientProvider client={qc}>
        <OutlineAndVersionsRail
          pageId="page-1"
          projectKey="KAN"
          page={{
            id: 'page-1',
            canonical_key: 'docs/page-1',
            doc_id: 'doc-1',
            parent_page_id: null,
            workspace_id: 'ws-1',
            title: 'Doc Page',
            body_markdown: '# V2',
            body_sha256: 'c'.repeat(40),
            hierarchy_path: 'docs.page_1',
            version_seq: 2,
            sort_rank: '0|h:',
            breadcrumbs: [],
            outline: [],
            access_manifest: {},
            capabilities: ['VIEW'],
            object_links: [],
          }}
        />
      </QueryClientProvider>,
    );

    fireEvent.click(screen.getByTestId('rail-tab-history'));
    const verItem = await screen.findByTestId('version-item-v2');
    expect(verItem.getAttribute('role')).toBe('option');
    fireEvent.keyDown(verItem, { key: ' ' });
    expect(verItem.getAttribute('aria-selected')).toBe('true');

    fireEvent.click(screen.getByTestId('rail-tab-outline'));
    fireEvent.click(screen.getByTestId('open-link-issue-picker-btn'));
    const issueOpt = await screen.findByTestId('link-issue-result-KAN-1');
    expect(issueOpt.getAttribute('role')).toBe('option');
    fireEvent.keyDown(issueOpt, { key: 'Enter' });
    expect(issueOpt.getAttribute('aria-selected')).toBe('true');
  });

  it('dismisses HardWipOverrideModal cleanly on Escape key', () => {
    const onCancel = vi.fn();
    render(
      <HardWipOverrideModal
        isOpen={true}
        state={{
          id: 'st-1',
          name: 'In Progress',
          group: 'started',
          sort_order: 1,
          wip_hard_limit: 2,
        }}
        count={2}
        onCancel={onCancel}
        onSubmit={vi.fn()}
      />,
    );

    fireEvent.keyDown(window, { key: 'Escape' });
    expect(onCancel).toHaveBeenCalledTimes(1);
  });

  it('prevents child link Enter/Space bubbling from double-triggering composite YourWorkView card', async () => {
    const onOpenPeekSpy = vi.fn();
    vi.mocked(apiFetch).mockImplementation(async (_method, url) => {
      await Promise.resolve();
      if (url === '/api/v1/auth/me') {
        return { id: 'u1', handle: 'alice', display_name: 'Alice', email: 'alice@example.com' };
      }
      if (url === '/api/v1/projects') {
        return [{ id: 'p1', key: 'KAN', name: 'Kanban' }];
      }
      if (url.includes('/notifications')) {
        return { items: [] };
      }
      if (url.includes('/projects/KAN/issues')) {
        return [
          {
            id: 'i1',
            key: 'KAN-101',
            summary: 'Test composite bubble guard',
            project_key: 'KAN',
            created_by_id: 'u1',
            state: { id: 's1', name: 'Todo', slug: 'todo', group: 'unstarted' },
            priority: { id: 'pr1', name: 'High', slug: 'high', label: 'High' },
            assignees: [{ id: 'u1', principal: { id: 'u1', handle: 'alice' } }],
            subscribed: false,
          },
        ];
      }
      return [];
    });

    const handleOpenPeekEvent = (ev: Event): void => {
      onOpenPeekSpy((ev as CustomEvent<{ issueKey: string }>).detail.issueKey);
    };
    window.addEventListener('kb:open-issue-peek', handleOpenPeekEvent);

    try {
      const qc = makeQueryClient();
      render(
        <QueryClientProvider client={qc}>
          <MemoryRouter initialEntries={['/your-work']}>
            <YourWorkView />
          </MemoryRouter>
        </QueryClientProvider>,
      );

      const card = await screen.findByTestId('your-work-item-KAN-101');
      const childLink = screen.getByTestId('peek-link-KAN-101');

      // Child keydown must NOT trigger parent card's keydown handler
      fireEvent.keyDown(childLink, { key: 'Enter' });
      expect(onOpenPeekSpy).not.toHaveBeenCalled();

      // Direct keydown on card element itself triggers peek once
      fireEvent.keyDown(card, { key: 'Enter' });
      await waitFor(() => {
        expect(onOpenPeekSpy).toHaveBeenCalledTimes(1);
      });
      expect(onOpenPeekSpy).toHaveBeenCalledWith('KAN-101');
    } finally {
      window.removeEventListener('kb:open-issue-peek', handleOpenPeekEvent);
    }
  });

  it('prunes zero-scale transforms linearly in <20ms on 5000-comma hostile payload and strips VS16 thumbs', () => {
    expect(hasZeroScaleTransform('scale(0)')).toBe(true);
    expect(hasZeroScaleTransform('scaleX(0)')).toBe(true);
    expect(hasZeroScaleTransform('scaleY(-0.0)')).toBe(true);
    expect(hasZeroScaleTransform('scale3d(1, 0, 1)')).toBe(true);
    expect(hasZeroScaleTransform('scale3d(1, 1, 1)')).toBe(false);

    const adversarial = `scale3d(0,0,0${',0'.repeat(5000)}!`;
    const html = `<p>Safe<span style="transform: ${adversarial}">TEXT</span><span style="transform: scale(0)">HIDDEN1</span><span style="transform: scaleX(0)">HIDDEN2</span><span style="transform: scaleY(0)">HIDDEN3</span><span style="transform: scale3d(1, 0, 1)">HIDDEN4</span></p>`;
    const t0 = performance.now();
    const adversarialDetected = hasZeroScaleTransform(adversarial);
    const elapsedMs = performance.now() - t0;
    expect(adversarialDetected).toBe(false);
    expect(elapsedMs).toBeLessThan(20);
    const res = pruneHiddenDom(html);
    expect(res.prunedHtml).not.toContain('HIDDEN1');
    expect(res.prunedHtml).not.toContain('HIDDEN2');
    expect(res.prunedHtml).not.toContain('HIDDEN3');
    expect(res.prunedHtml).not.toContain('HIDDEN4');

    expect(stripLeadingThumb('👍kanban')).toBe('kanban');
    expect(stripLeadingThumb('👍\uFE0F kanban')).toBe('kanban');
    expect(stripLeadingThumb('👍 👍   Fix')).toBe('Fix');
  });

  it('evicts oldest LRU MermaidWorkerClient cache entry cleanly when capacity is exceeded', async () => {
    const fakeWorker = {
      postMessage: vi.fn((msg: { requestId: string; source: string }) => {
        queueMicrotask(() => {
          fakeWorker.onmessage?.({
            data: { requestId: msg.requestId, ok: true, svg: `<svg>${msg.source}</svg>` },
          } as MessageEvent);
        });
      }),
      terminate: vi.fn(),
      onmessage: null as ((event: MessageEvent) => void) | null,
      onerror: null,
      onmessageerror: null,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      dispatchEvent: vi.fn(() => true),
    } satisfies Worker;

    const client = new MermaidWorkerClient({
      workerFactory: () => fakeWorker,
    });

    for (let i = 0; i <= MAX_MERMAID_CACHE_ENTRIES; i += 1) {
      const res = await client.render(`graph TD\n  A${String(i)} --> B`);
      expect(res.ok).toBe(true);
    }

    // Entry 0 should have been evicted; entry 1 should remain cached
    const hit1 = await client.render('graph TD\n  A1 --> B');
    expect(hit1.ok).toBe(true);
    if (hit1.ok) {
      expect(hit1.cached).toBe(true);
    }

    const miss0 = await client.render('graph TD\n  A0 --> B');
    expect(miss0.ok).toBe(true);
    if (miss0.ok) {
      expect(miss0.cached).toBeUndefined();
    }
    expect(fakeWorker.postMessage).toHaveBeenCalledTimes(MAX_MERMAID_CACHE_ENTRIES + 2);
  });
});
