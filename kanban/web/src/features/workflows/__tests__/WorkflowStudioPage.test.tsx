// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import React from 'react';
import { describe, expect, it, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router';
import { WorkflowStudioPage } from '../WorkflowStudioPage';
import { AttachHookDialog } from '../AttachHookDialog';
import { CustomFieldDefinitionEditor } from '../../custom-fields/CustomFieldDefinitionEditor';
import * as api from '../api';
import * as client from '../../../api/client';
import { qk } from '../../../api/queryKeys';
import { Aal2StepUpCancelledError } from '../../../api/client';

describe('WorkflowStudioPage (KB-P5-24, S14.4)', () => {
  let queryClient: QueryClient;

  beforeEach(() => {
    queryClient = new QueryClient({
      defaultOptions: {
        queries: { retry: false, staleTime: Infinity },
      },
    });
    vi.restoreAllMocks();
  });

  function renderPage(
    props: { isAdmin?: boolean; projectKey?: string; initialEntries?: string[] } = {},
  ) {
    return render(
      <QueryClientProvider client={queryClient}>
        <MemoryRouter
          initialEntries={
            props.initialEntries ?? [`/projects/${props.projectKey ?? 'KAN'}/settings/workflows`]
          }
        >
          <WorkflowStudioPage
            projectKeyOverride={props.projectKey ?? 'KAN'}
            isAdmin={props.isAdmin ?? true}
          />
        </MemoryRouter>
      </QueryClientProvider>,
    );
  }

  it('renders In Review -> Done card with the 3 S14.4 hooks matching wireframe (Mandatory Test Case 1)', async () => {
    vi.spyOn(api, 'fetchWorkflowHooks').mockResolvedValue(api.DEFAULT_S14_4_RULES);

    renderPage();

    // Verify header
    await waitFor(() => {
      expect(screen.getByText(/Scripted Workflows & Transition Helpers/i)).toBeDefined();
      expect(screen.getByText('KAN')).toBeDefined();
    });

    // Verify top arrow bar
    expect(screen.getByTestId('active-hooks-count').textContent).toContain('3 Active Hooks');
    expect(screen.getByText(/In Review/i)).toBeDefined();
    expect(screen.getByText(/Done/i)).toBeDefined();

    // Verify 3 hooks in order
    expect(screen.getByText('require-qa-proof-link')).toBeDefined();
    expect(screen.getByText('forensic-code-check')).toBeDefined();
    expect(screen.getByText('sec-invariant-scan')).toBeDefined();

    // Verify sync hook details
    expect(screen.getByText('⚡ [Sync Wasm Validator]')).toBeDefined();
    expect(screen.getByTestId('hook-latency-hook-1').textContent).toContain('<2ms');

    // Verify agent hook details
    expect(screen.getByText('(${context} | agy -p)')).toBeDefined();
    expect(screen.getByText('(ollama/qwen2.5-coder)')).toBeDefined();
    expect(screen.getAllByText('kanban-main')[0]).toBeDefined();
    expect(screen.getAllByText(/\(:ro mount\)/i)[0]).toBeDefined();
    expect(screen.getByText('[labels]')).toBeDefined();

    // Verify popover details for agent
    const emojiPill = screen.getByTestId('emoji-hint-hook-2');
    expect(emojiPill).toBeDefined();
    fireEvent.click(emojiPill);

    await waitFor(() => {
      expect(screen.getByTestId('emoji-hint-hook-2-popup')).toBeDefined();
      expect(screen.getByText(/Harness: cli_pipe/i)).toBeDefined();
    });
  });

  it('reorders hooks with keyboard Move up and toggles enabled state (Mandatory Test Case 2)', async () => {
    vi.spyOn(api, 'fetchWorkflowHooks').mockResolvedValue(api.DEFAULT_S14_4_RULES);
    const reorderSpy = vi.spyOn(api, 'reorderWorkflowHooks').mockResolvedValue(undefined);
    const disableSpy = vi.spyOn(api, 'disableWorkflowHook').mockResolvedValue(undefined);

    renderPage();

    await waitFor(() => {
      expect(screen.getByText('forensic-code-check')).toBeDefined();
    });

    // Move hook 2 (forensic-code-check) up
    const moveUpBtn = screen.getByRole('button', { name: 'Move forensic-code-check up' });
    fireEvent.click(moveUpBtn);

    await waitFor(() => {
      expect(reorderSpy).toHaveBeenCalledWith(
        'KAN',
        expect.objectContaining({
          transition: { from_state: 'In Review', to_state: 'Done' },
          ordered_hook_ids: ['hook-2', 'hook-1', 'hook-3'],
        }),
      );
    });

    // Toggle hook 1 disabled
    const toggleSwitch = screen.getByRole('checkbox', { name: 'Toggle require-qa-proof-link' });
    fireEvent.click(toggleSwitch);

    await waitFor(() => {
      expect(disableSpy).toHaveBeenCalledWith('hook-1');
    });
  });

  it('renders uniform Not found or no access for non-admin user with 0 write calls (Mandatory Test Case 5)', async () => {
    const createSpy = vi.spyOn(api, 'createWorkflowHook');
    const reorderSpy = vi.spyOn(api, 'reorderWorkflowHooks');

    renderPage({ isAdmin: false });

    await waitFor(() => {
      expect(screen.getByText('Not found or no access')).toBeDefined();
    });

    expect(screen.queryByText(/Scripted Workflows & Transition Helpers/i)).toBeNull();
    expect(createSpy).not.toHaveBeenCalled();
    expect(reorderSpy).not.toHaveBeenCalled();
  });

  it('safely escapes hostile hook names and rejection reasons without script injection (Mandatory Test Case 5)', async () => {
    const hostileRules: api.TransitionRule[] = [
      {
        from_state: 'In Progress',
        to_state: 'In Review',
        active_hook_count: 1,
        hooks: [
          {
            id: 'hostile-hook-1',
            name: '<img src=x onerror=alert(1)>',
            from_state: 'In Progress',
            to_state: 'In Review',
            hook_kind: 'sync_validator',
            sort_rank: '0001',
            failure_policy: 'fail_closed',
            manifest_sha256: 'deadbeef',
            is_enabled: true,
            description: '<script>alert("xss")</script>',
          },
        ],
      },
    ];

    vi.spyOn(api, 'fetchWorkflowHooks').mockResolvedValue(hostileRules);

    const { container } = renderPage();

    await waitFor(() => {
      expect(screen.getByText('<img src=x onerror=alert(1)>')).toBeDefined();
    });

    // Zero injected img or script elements
    expect(container.querySelectorAll('img[src="x"]')).toHaveLength(0);
    expect(container.querySelectorAll('script')).toHaveLength(0);
  });

  it('silently ignores Aal2StepUpCancelledError on hook detach (Mandatory Test Case 5)', async () => {
    vi.spyOn(api, 'fetchWorkflowHooks').mockResolvedValue(api.DEFAULT_S14_4_RULES);

    const deleteSpy = vi.spyOn(api, 'deleteWorkflowHook').mockRejectedValueOnce(
      new Aal2StepUpCancelledError(),
    );

    renderPage();

    await waitFor(() => {
      expect(screen.getByText('require-qa-proof-link')).toBeDefined();
    });

    // Detach hook 1
    const detachBtn = screen.getByRole('button', { name: 'Detach require-qa-proof-link' });
    fireEvent.click(detachBtn);

    await waitFor(() => {
      expect(deleteSpy).toHaveBeenCalledWith('hook-1');
    });

    expect(screen.queryByText('Admin Verification Required (AAL2)')).toBeNull();
  });

  it('silently ignores Aal2StepUpCancelledError on hook toggle (KAN-393)', async () => {
    vi.spyOn(api, 'fetchWorkflowHooks').mockResolvedValue(api.DEFAULT_S14_4_RULES);

    const disableSpy = vi.spyOn(api, 'disableWorkflowHook').mockRejectedValueOnce(
      new Aal2StepUpCancelledError(),
    );

    renderPage();

    await waitFor(() => {
      expect(screen.getByText('require-qa-proof-link')).toBeDefined();
    });

    const toggleBtn = screen.getByRole('checkbox', { name: 'Toggle require-qa-proof-link' });
    fireEvent.click(toggleBtn);

    await waitFor(() => {
      expect(disableSpy).toHaveBeenCalledWith('hook-1');
    });

    expect(screen.queryByText('Admin Verification Required (AAL2)')).toBeNull();
  });

  it('renders empty state CTA when transition has 0 hooks (Mandatory Test Case 6)', async () => {
    const emptyRules: api.TransitionRule[] = [
      {
        from_state: 'Backlog',
        to_state: 'In Progress',
        active_hook_count: 0,
        hooks: [],
      },
    ];

    vi.spyOn(api, 'fetchWorkflowHooks').mockResolvedValue(emptyRules);

    renderPage();

    await waitFor(() => {
      expect(screen.getByTestId('empty-hooks-cta').textContent).toContain(
        "No hooks configured for this transition. Click '+ Add Hook' to attach a validator or agent gate.",
      );
    });
  });

  it('rolls back optimistic order and shows alert on 422 REORDER_SET_MISMATCH (Mandatory Test Case 6)', async () => {
    vi.spyOn(api, 'fetchWorkflowHooks').mockResolvedValue(api.DEFAULT_S14_4_RULES);
    vi.spyOn(api, 'reorderWorkflowHooks').mockRejectedValue(
      new Error('Reorder failed: 422 REORDER_SET_MISMATCH'),
    );

    renderPage();

    await waitFor(() => {
      expect(screen.getByText('forensic-code-check')).toBeDefined();
    });

    // Move hook 2 up
    const moveUpBtn = screen.getByRole('button', { name: 'Move forensic-code-check up' });
    fireEvent.click(moveUpBtn);

    await waitFor(() => {
      expect(screen.getByRole('alert').textContent).toContain('422 REORDER_SET_MISMATCH');
    });
  });

  it('reads ?to_state= and ?attach=1 on mount to auto-open AttachHookDialog', async () => {
    vi.spyOn(api, 'fetchWorkflowHooks').mockResolvedValue(api.DEFAULT_S14_4_RULES);
    vi.spyOn(api, 'fetchProjectStates').mockResolvedValue([
      { id: 'st-1', name: 'Backlog' },
      { id: 'st-2', name: 'In Progress' },
      { id: 'st-3', name: 'Done' },
    ]);

    renderPage({
      initialEntries: ['/projects/KAN/settings/workflows?to_state=In%20Progress&attach=1'],
    });

    await waitFor(() => {
      expect(screen.getByRole('dialog', { name: /Attach Workflow/i })).toBeDefined();
    });
  });

  it('renders project empty state when rules array is empty', async () => {
    vi.spyOn(api, 'fetchWorkflowHooks').mockResolvedValue([]);

    renderPage();

    await waitFor(() => {
      expect(
        screen.getByText(/No workflow transition rules configured for Project KAN/i),
      ).toBeDefined();
    });
  });

  it('handles edit hook, detach hook, and AAL2 cancellation without error banners', async () => {
    vi.spyOn(api, 'fetchWorkflowHooks').mockResolvedValue(api.DEFAULT_S14_4_RULES);
    const deleteSpy = vi.spyOn(api, 'deleteWorkflowHook').mockResolvedValue(undefined);
    vi.spyOn(api, 'disableWorkflowHook')
      .mockRejectedValueOnce(new Aal2StepUpCancelledError())
      .mockResolvedValueOnce(undefined);

    renderPage();

    await waitFor(() => {
      expect(screen.getByText('require-qa-proof-link')).toBeDefined();
    });

    // 1. Edit hook
    const editBtn = screen.getByRole('button', { name: 'Edit require-qa-proof-link' });
    fireEvent.click(editBtn);
    expect(screen.getByRole('dialog', { name: /Edit Hook/i })).toBeDefined();

    // Close dialog
    const cancelBtn = screen.getByRole('button', { name: /Cancel/i });
    fireEvent.click(cancelBtn);

    // 2. Detach hook
    const detachBtn = screen.getByRole('button', { name: 'Detach require-qa-proof-link' });
    fireEvent.click(detachBtn);
    await waitFor(() => {
      expect(deleteSpy).toHaveBeenCalledWith('hook-1');
    });

    // 3. Toggle hook with AAL2 cancellation
    const toggle = screen.getByRole('checkbox', { name: 'Toggle require-qa-proof-link' });
    fireEvent.click(toggle);

    await waitFor(() => {
      expect(api.disableWorkflowHook).toHaveBeenCalled();
    });
    expect(screen.queryByText('Admin Verification Required (AAL2)')).toBeNull();
  });

  it('renders rules with from_state === null, handles non-AAL2 error on toggle, and resolves route projectKey param', async () => {
    const rulesWithNullFrom: api.TransitionRule[] = [
      {
        from_state: null,
        to_state: 'In Progress',
        active_hook_count: 1,
        hooks: [
          {
            ...api.DEFAULT_S14_4_RULES[0]?.hooks[0],
            id: 'h-any-state',
            name: 'any-state-hook',
            from_state: null,
            to_state: 'In Progress',
          } as api.WorkflowHook,
        ],
      },
    ];

    vi.spyOn(api, 'fetchWorkflowHooks').mockResolvedValue(rulesWithNullFrom);
    vi.spyOn(api, 'disableWorkflowHook').mockRejectedValue(new Error('Generic network error'));

    // Render with route params and NO projectKeyOverride
    render(
      <QueryClientProvider client={queryClient}>
        <MemoryRouter initialEntries={['/projects/CUSTOM_PRJ/settings/workflows']}>
          <WorkflowStudioPage isAdmin={true} />
        </MemoryRouter>
      </QueryClientProvider>,
    );

    await waitFor(() => {
      expect(screen.getByText(/Any State/)).toBeDefined();
      expect(screen.getByText('any-state-hook')).toBeDefined();
    });

    // Toggle hook with generic error (exercises non-AAL2 branch)
    const toggle = screen.getByRole('checkbox', { name: 'Toggle any-state-hook' });
    fireEvent.click(toggle);

    // Render with no projectKeyOverride and no route params (fallback to KAN)
    const { unmount } = render(
      <QueryClientProvider client={queryClient}>
        <MemoryRouter initialEntries={['/settings/workflows']}>
          <WorkflowStudioPage isAdmin={true} />
        </MemoryRouter>
      </QueryClientProvider>,
    );

    await waitFor(() => {
      expect(screen.getAllByText(/Any State/).length).toBeGreaterThan(0);
    });
    unmount();
  });

  describe('Progressive Disclosure (KB-ADVANCED-DISCLOSURE-03 / KAN-369)', () => {
    it('Positive case 2: AttachHookDialog renders hook trigger and action with advanced execution policies collapsed', () => {
      render(
        <AttachHookDialog
          isOpen={true}
          projectKey="KAN"
          states={api.DEFAULT_PROJECT_STATES}
          agentDefinitions={[]}
          wasmModules={api.DEFAULT_WASM_MODULES}
          onSave={vi.fn()}
          onClose={vi.fn()}
        />,
      );

      // Primary trigger and action fields are directly visible
      expect(screen.getByLabelText(/From State/i, { selector: 'select' })).toBeDefined();
      expect(screen.getByLabelText(/To State/i, { selector: 'select' })).toBeDefined();
      expect(screen.getByLabelText(/Hook Name/i, { selector: 'input' })).toBeDefined();
      expect(screen.getByText('Sync Wasm Validator')).toBeDefined();

      // Advanced Hook Settings section is collapsed by default
      const advSection = screen.getByTestId<HTMLDetailsElement>('attach-hook-advanced-section');
      expect(advSection.open).toBe(false);
      expect(screen.getByTestId('attach-hook-advanced-section-toggle').getAttribute('aria-expanded')).toBe('false');

      // Active overrides badge is displayed
      expect(screen.getByTestId('attach-hook-advanced-section-toggle').textContent).toContain('custom setting');

      // Toggle open
      fireEvent.click(screen.getByTestId('attach-hook-advanced-section-toggle'));
      expect(advSection.open).toBe(true);
      expect(screen.getByRole('combobox', { name: /^Failure Policy/i })).toBeDefined();
      expect(screen.getByLabelText(/Approved WebAssembly Module/i)).toBeDefined();
      expect(screen.getByText(/Allowed Mutable Fields/i)).toBeDefined();
      expect(screen.getByTestId('hook-execution-logs-section')).toBeDefined();
    });

    it('Positive case 3: CustomFieldDefinitionEditor collapses raw JSON format metadata behind Advanced mode', async () => {
      render(
        <QueryClientProvider client={queryClient}>
          <CustomFieldDefinitionEditor projectKey="KAN" isAdmin={true} />
        </QueryClientProvider>,
      );

      // Primary basic properties are rendered
      expect(await screen.findByTestId('field-name-input')).toBeDefined();
      expect(screen.getByTestId('field-slug-input')).toBeDefined();
      expect(screen.getByTestId('field-flavor-select')).toBeDefined();
      expect(screen.getByTestId('output-format-select')).toBeDefined();
      expect(screen.getByTestId('is-enabled-checkbox')).toBeDefined();

      // Advanced format & sandbox script section is collapsed by default
      const advSection = screen.getByTestId<HTMLDetailsElement>('custom-field-advanced-section');
      expect(advSection.open).toBe(false);
      expect(screen.getByTestId('custom-field-advanced-section-toggle').getAttribute('aria-expanded')).toBe('false');

      // Toggle open
      fireEvent.click(screen.getByTestId('custom-field-advanced-section-toggle'));
      expect(advSection.open).toBe(true);
      expect(screen.getByTestId('format-metadata-textarea')).toBeDefined();
      expect(screen.getByTestId('script-source-textarea')).toBeDefined();
      expect(screen.getByTestId('custom-field-test-panel')).toBeDefined();
    });
  });

  describe('HookPipelineRow Metadata & Timeout (KAN-431)', () => {
    it('omits kanban-main when repo_binding_slug is null and displays 180s real agent timeout', async () => {
      const customRules: api.TransitionRule[] = [
        {
          from_state: 'In Progress',
          to_state: 'Done',
          active_hook_count: 1,
          hooks: [
            {
              id: 'hook-custom-timeout',
              name: 'long-thinking-agent',
              from_state: 'In Progress',
              to_state: 'Done',
              hook_kind: 'agent_interceptor',
              sort_rank: '0000000000000001',
              failure_policy: 'fail_closed',
              manifest_sha256: '4f53cda18c2baa0c0354bb5f9a3ecbe5ed12ab4d8e11ba873c2f11161202b945',
              is_enabled: true,
              agent_slug: 'ollama-reasoner',
              agent_display_name: 'Ollama Reasoner',
              harness_kind: 'in_app_sdk',
              provider_kind: 'ollama',
              model_id: 'nemotron-3-super:latest',
              timeout_ms: 180000,
              repo_binding_slug: null,
              repo_access_mode: 'none',
              mcp_access_summary: 'Read-Only (KAN)',
              allowed_mutable_fields: [],
            },
          ],
        },
      ];

      vi.spyOn(api, 'fetchWorkflowHooks').mockResolvedValue(customRules);

      renderPage();

      await waitFor(() => {
        expect(screen.getByText('long-thinking-agent')).toBeDefined();
      });

      // Assert 3m is displayed (180,000 ms formatted as 3m)
      const latencyPill = screen.getByTestId('hook-latency-hook-custom-timeout');
      expect(latencyPill.textContent).toBe('3m');

      // Assert kanban-main and Repo badge are NOT rendered in this hook row
      const hookRow = screen.getByTestId('hook-pipeline-row-hook-custom-timeout');
      expect(hookRow.textContent).not.toContain('kanban-main');
      expect(hookRow.textContent).not.toContain('Repo:');
    });

    it('resolves agent timeout from agents query when hook timeout_ms is absent and omits repo badge when access mode is none', async () => {
      const customRules: api.TransitionRule[] = [
        {
          from_state: 'In Progress',
          to_state: 'Done',
          active_hook_count: 1,
          hooks: [
            {
              id: 'hook-agent-lookup',
              name: 'lookup-agent-gate',
              from_state: 'In Progress',
              to_state: 'Done',
              hook_kind: 'agent_interceptor',
              sort_rank: '0000000000000001',
              failure_policy: 'fail_closed',
              manifest_sha256: '7b52009b64fd0a2a49e6d8a939753077792b055425eee527861182c611383145',
              is_enabled: true,
              agent_slug: 'forensic-code-check',
              harness_kind: 'cli_pipe',
              repo_binding_slug: 'my-repo',
              repo_access_mode: 'none', // Mode is none -> should NOT render badge
            },
          ],
        },
      ];

      vi.spyOn(api, 'fetchWorkflowHooks').mockResolvedValue(customRules);
      vi.spyOn(api, 'fetchAgentDefinitions').mockResolvedValue([
        {
          id: 'agent-1',
          slug: 'forensic-code-check',
          display_name: 'Forensic Code Check',
          harness_kind: 'cli_pipe',
          timeout_ms: 300000,
          cli_args: [],
          repo_access_mode: 'none',
        },
      ]);

      renderPage();

      await waitFor(() => {
        expect(screen.getByText('lookup-agent-gate')).toBeDefined();
      });

      // Resolved 5m from agent definition (300000 ms formatted as 5m)
      const latencyPill = screen.getByTestId('hook-latency-hook-agent-lookup');
      expect(latencyPill.textContent).toBe('5m');
      expect(latencyPill.getAttribute('title')).toBe('agent default');

      // repo_access_mode === 'none' -> repo badge omitted
      expect(screen.queryByText('my-repo')).toBeNull();
    });

    it('supports configuring and saving project default gate timeout with presets (KAN-437)', async () => {
      vi.spyOn(api, 'fetchWorkflowHooks').mockResolvedValue([]);
      const fetchSpy = vi.spyOn(client, 'apiFetch').mockResolvedValue({ default_gate_timeout_ms: 3600000 });

      renderPage();

      await waitFor(() => {
        expect(screen.getByTestId('project-default-gate-timeout-input')).toBeDefined();
      });

      const input = screen.getByTestId<HTMLInputElement>('project-default-gate-timeout-input');
      const currentBadge = screen.getByTestId('project-timeout-current-badge');
      expect(currentBadge.textContent).toBe('Agent Default');

      // Click 30m and 60m presets, then save 60m (3,600,000 ms)
      fireEvent.click(screen.getByTestId('project-timeout-preset-30m'));
      expect(input.value).toBe('1800000');
      expect(currentBadge.textContent).toBe('1800000 ms');

      fireEvent.click(screen.getByTestId('project-timeout-preset-60m'));
      expect(input.value).toBe('3600000');
      expect(currentBadge.textContent).toBe('3600000 ms');

      // Click Save
      fireEvent.click(screen.getByTestId('save-project-gate-timeout-btn'));

      await waitFor(() => {
        expect(fetchSpy).toHaveBeenCalledWith(
          'PATCH',
          '/api/v1/projects/KAN',
          expect.objectContaining({
            body: JSON.stringify({ default_gate_timeout_ms: 3600000 }),
          }),
        );
        expect(screen.getByTestId('project-timeout-success').textContent).toContain('3600000 ms');
      });
    });

    it('validates client-side [1000, 3600000] range and rejects out-of-range project timeout with alert (KAN-437)', async () => {
      vi.spyOn(api, 'fetchWorkflowHooks').mockResolvedValue([]);
      const fetchSpy = vi.spyOn(client, 'apiFetch').mockResolvedValue({});

      renderPage();

      await waitFor(() => {
        expect(screen.getByTestId('project-default-gate-timeout-input')).toBeDefined();
      });

      const input = screen.getByTestId<HTMLInputElement>('project-default-gate-timeout-input');

      // Enter value below 1000
      fireEvent.change(input, { target: { value: '500' } });
      fireEvent.click(screen.getByTestId('save-project-gate-timeout-btn'));

      expect(fetchSpy).not.toHaveBeenCalledWith('PATCH', '/api/v1/projects/KAN', expect.anything());
      expect(screen.getByTestId('project-timeout-error').textContent).toContain('1,000 and 3,600,000 ms');

      // Enter value above 3600000
      fireEvent.change(input, { target: { value: '3700000' } });
      fireEvent.click(screen.getByTestId('save-project-gate-timeout-btn'));

      expect(fetchSpy).not.toHaveBeenCalledWith('PATCH', '/api/v1/projects/KAN', expect.anything());
      expect(screen.getByTestId('project-timeout-error').textContent).toContain('1,000 and 3,600,000 ms');

      // Exercise 1m, 5m, 10m, 20m, 30m, 60m, Inherit presets and empty input clear
      fireEvent.click(screen.getByTestId('project-timeout-preset-1m'));
      expect(input.value).toBe('60000');
      fireEvent.click(screen.getByTestId('project-timeout-preset-5m'));
      expect(input.value).toBe('300000');
      fireEvent.click(screen.getByTestId('project-timeout-preset-10m'));
      expect(input.value).toBe('600000');
      fireEvent.click(screen.getByTestId('project-timeout-preset-20m'));
      expect(input.value).toBe('1200000');
      fireEvent.click(screen.getByTestId('project-timeout-preset-30m'));
      expect(input.value).toBe('1800000');
      fireEvent.click(screen.getByTestId('project-timeout-preset-60m'));
      expect(input.value).toBe('3600000');
      fireEvent.click(screen.getByTestId('project-timeout-preset-clear'));
      expect(input.value).toBe('');
      fireEvent.change(input, { target: { value: '120000' } });
      expect(input.value).toBe('120000');
      fireEvent.change(input, { target: { value: '' } });
      expect(input.value).toBe('');
    });

    it('KAN-601: renders embedded mode with h2 heading, hides back-link, and dismisses sync alert', async () => {
      vi.spyOn(api, 'fetchWorkflowHooks').mockResolvedValue([]);
      vi.spyOn(api, 'syncDefaultWorkflowHooks').mockResolvedValue([]);
      vi.spyOn(client, 'apiFetch').mockResolvedValue({ is_project_admin: true });

      const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
      render(
        <QueryClientProvider client={qc}>
          <MemoryRouter initialEntries={['/projects/KAN/settings?tab=workflows']}>
            <WorkflowStudioPage projectKeyOverride="KAN" embedded />
          </MemoryRouter>
        </QueryClientProvider>,
      );

      const studio = await screen.findByTestId('workflow-studio-page');
      expect(studio.className).toContain('workflow-studio--embedded');
      expect(
        await screen.findByRole('heading', { level: 2, name: /Scripted Workflows/i }),
      ).toBeDefined();
      expect(screen.queryByText(/Back to Project Settings/i)).toBeNull();

      // Trigger sync defaults and dismiss the alert banner
      fireEvent.click(screen.getByTestId('sync-default-hooks-btn'));
      const statusAlert = await screen.findByTestId('sync-defaults-status');
      expect(statusAlert).toBeDefined();
      fireEvent.click(screen.getByRole('button', { name: 'Dismiss' }));
      expect(screen.queryByTestId('sync-defaults-status')).toBeNull();

      // Exercise Inherit (null) timeout save, Error rejection, and string rejection
      const patchSpy = vi.spyOn(client, 'apiFetch');
      fireEvent.click(screen.getByTestId('project-timeout-preset-clear'));
      fireEvent.click(screen.getByTestId('save-project-gate-timeout-btn'));
      await waitFor(() => {
        expect(screen.getByTestId('project-timeout-success').textContent).toContain('agent defaults');
      });

      patchSpy.mockRejectedValueOnce(new Error('Custom timeout save failure'));
      fireEvent.click(screen.getByTestId('save-project-gate-timeout-btn'));
      expect(await screen.findByTestId('project-timeout-error')).toBeDefined();

      patchSpy.mockRejectedValueOnce('non-error rejection');
      fireEvent.click(screen.getByTestId('save-project-gate-timeout-btn'));
      await waitFor(() => {
        expect(screen.getByTestId('project-timeout-error').textContent).toContain(
          'Failed to update project default gate timeout.',
        );
      });
    });

    it('KAN-986: displays Unlock All Locked Tickets (N) when locked issues exist and confirms bulk reset', async () => {
      vi.spyOn(api, 'fetchWorkflowHooks').mockResolvedValue([]);
      const apiFetchSpy = vi.spyOn(client, 'apiFetch').mockImplementation(
        (method: string, path: string) => {
          if (method === 'GET' && path === '/api/v1/projects/{project_ref}/issues') {
            return Promise.resolve({
              items: [
                {
                  id: 'iss-1',
                  key: 'KAN-1',
                  summary: 'Locked ticket',
                  state_id: 'st-1',
                  board_rank: '0001',
                  rework_tripped_at: '2026-12-31T18:00:00Z',
                },
              ],
              next_cursor: null,
            });
          }
          if (method === 'POST' && path === '/api/v1/projects/{project_ref}/reset-rework-breakers') {
            return Promise.resolve({
              status: 'reset',
              project_key: 'KAN',
              unlocked_count: 1,
              unlocked_keys: ['KAN-1'],
              skipped_pending_keys: [],
            });
          }
          return Promise.resolve({ is_project_admin: true });
        },
      );

      queryClient.setQueryData(qk.me(), { id: 'human-admin-986', principal_type: 'USER', is_agent: false });
      renderPage({ isAdmin: true });

      const unlockBtn = await screen.findByTestId('workflow-unlock-all-vetos-btn');
      expect(unlockBtn.textContent).toContain('Unlock All Locked Tickets (1)');
      fireEvent.click(unlockBtn);

      const modal = screen.getByTestId('clear-veto-lock-modal');
      expect(modal.textContent).toContain('Unlock 1 locked ticket in KAN?');
      fireEvent.click(screen.getByTestId('clear-veto-lock-confirm-btn'));

      await waitFor(() => {
        expect(apiFetchSpy).toHaveBeenCalledWith(
          'POST',
          '/api/v1/projects/{project_ref}/reset-rework-breakers',
          {
            params: { project_ref: 'KAN' },
            body: { note: null },
          },
        );
      });
      expect(await screen.findByTestId('project-rework-success')).toBeDefined();
    });

    it('KAN-986: hides Unlock All Locked Tickets button for agent and non-admin callers', async () => {
      vi.spyOn(api, 'fetchWorkflowHooks').mockResolvedValue([]);
      vi.spyOn(client, 'apiFetch').mockImplementation((method: string, path: string) => {
        if (method === 'GET' && path === '/api/v1/projects/{project_ref}/issues') {
          return Promise.resolve({
            items: [
              {
                id: 'iss-1',
                key: 'KAN-1',
                summary: 'Locked ticket',
                state_id: 'st-1',
                board_rank: '0001',
                rework_tripped_at: '2026-12-31T18:00:00Z',
              },
            ],
            next_cursor: null,
          });
        }
        return Promise.resolve({ is_project_admin: true });
      });

      // Agent caller with admin prop must not see the Unlock All button
      const agentClient = new QueryClient({
        defaultOptions: { queries: { retry: false, staleTime: Infinity } },
      });
      agentClient.setQueryData(['me'], { principal_type: 'agent', is_agent: true });
      const { unmount } = render(
        <QueryClientProvider client={agentClient}>
          <MemoryRouter initialEntries={['/projects/KAN/settings/workflows']}>
            <WorkflowStudioPage projectKeyOverride="KAN" isAdmin={true} />
          </MemoryRouter>
        </QueryClientProvider>,
      );

      await waitFor(() => {
        expect(screen.getByTestId('workflow-studio-page')).toBeDefined();
      });
      expect(screen.queryByTestId('workflow-unlock-all-vetos-btn')).toBeNull();
      unmount();

      // Non-admin caller must not see the Unlock All button
      renderPage({ isAdmin: false });
      await waitFor(() => {
        expect(screen.getByText('Not found or no access')).toBeDefined();
      });
      expect(screen.queryByTestId('workflow-unlock-all-vetos-btn')).toBeNull();
    });

    it('KAN-986: displays skipped pending count and modal error alert on bulk reset failure', async () => {
      vi.spyOn(api, 'fetchWorkflowHooks').mockResolvedValue([]);
      vi.spyOn(client, 'apiFetch').mockImplementation((method: string, path: string) => {
        if (method === 'GET' && path === '/api/v1/projects/{project_ref}/issues') {
          return Promise.resolve({
            items: [
              {
                id: 'iss-1',
                key: 'KAN-1',
                summary: 'Locked ticket 1',
                state_id: 'st-1',
                board_rank: '0001',
                rework_tripped_at: '2026-12-31T18:00:00Z',
              },
              {
                id: 'iss-2',
                key: 'KAN-2',
                summary: 'Locked ticket 2',
                state_id: 'st-1',
                board_rank: '0002',
                rework_tripped_at: '2026-12-31T18:05:00Z',
              },
            ],
            next_cursor: null,
          });
        }
        if (method === 'POST' && path === '/api/v1/projects/{project_ref}/reset-rework-breakers') {
          return Promise.reject(new Error('Server refused bulk unlock'));
        }
        return Promise.resolve({ is_project_admin: true });
      });

      queryClient.setQueryData(qk.me(), { id: 'human-admin-986', principal_type: 'USER', is_agent: false });
      renderPage({ isAdmin: true });

      const unlockBtn = await screen.findByTestId('workflow-unlock-all-vetos-btn');
      expect(unlockBtn.textContent).toContain('Unlock All Locked Tickets (2)');
      fireEvent.click(unlockBtn);
      fireEvent.click(screen.getByTestId('clear-veto-lock-confirm-btn'));

      await waitFor(() => {
        const modal = screen.getByTestId('clear-veto-lock-modal');
        const alertEl = modal.querySelector('[role="alert"]');
        expect(alertEl).not.toBeNull();
        expect(alertEl?.textContent).toContain('Server refused bulk unlock');
      });

      // Now simulate partial success with skipped_pending_keys
      vi.spyOn(client, 'apiFetch').mockImplementation((method: string, path: string) => {
        if (method === 'POST' && path === '/api/v1/projects/{project_ref}/reset-rework-breakers') {
          return Promise.resolve({
            status: 'reset',
            project_key: 'KAN',
            unlocked_count: 1,
            unlocked_keys: ['KAN-1'],
            skipped_pending_keys: ['KAN-2'],
          });
        }
        return Promise.resolve({ is_project_admin: true });
      });

      fireEvent.click(screen.getByTestId('clear-veto-lock-confirm-btn'));
      await waitFor(() => {
        expect(screen.getByTestId('project-rework-success').textContent).toContain(
          'Unlocked 1 tickets (1 skipped with pending gates).',
        );
      });
    });

    it('KAN-984: validates project default_max_rework_attempts bounds 0..20 and blocks out-of-range PATCH', async () => {
      vi.spyOn(api, 'fetchWorkflowHooks').mockResolvedValue([]);
      const patchCalls: unknown[] = [];
      vi.spyOn(client, 'apiFetch').mockImplementation(
        (method: string, path: string, opts?: { body?: unknown }) => {
          if (method === 'PATCH' && path === '/api/v1/projects/KAN') {
            patchCalls.push(typeof opts?.body === 'string' ? JSON.parse(opts.body) : null);
            return Promise.resolve({ default_max_rework_attempts: 0 });
          }
          if (method === 'GET' && path === '/api/v1/projects/{project_ref}/issues') {
            return Promise.resolve({ items: [], next_cursor: null });
          }
          return Promise.resolve({ is_project_admin: true, default_max_rework_attempts: 3 });
        },
      );

      renderPage({ isAdmin: true });

      const input = await screen.findByTestId('project-max-rework-input');
      const saveBtn = screen.getByTestId('save-project-max-rework-btn');

      // Out-of-range low (-1) must fail client-side without PATCH
      fireEvent.change(input, { target: { value: '-1' } });
      expect((await screen.findByTestId('project-rework-error')).textContent).toContain('between 0 (Disabled) and 20');
      fireEvent.click(saveBtn);
      expect(patchCalls.length).toBe(0);

      // Out-of-range high (21) must fail client-side without PATCH
      fireEvent.change(input, { target: { value: '21' } });
      expect((await screen.findByTestId('project-rework-error')).textContent).toContain('between 0 (Disabled) and 20');
      fireEvent.click(saveBtn);
      expect(patchCalls.length).toBe(0);

      // Valid lower bound (0) saves successfully
      fireEvent.change(input, { target: { value: '0' } });
      fireEvent.click(saveBtn);
      await waitFor(() => {
        expect(patchCalls).toContainEqual({ default_max_rework_attempts: 0 });
      });
      expect((await screen.findByTestId('project-rework-success')).textContent).toContain('disabled');

      // Valid upper bound (20) saves successfully
      fireEvent.change(input, { target: { value: '20' } });
      fireEvent.click(saveBtn);
      await waitFor(() => {
        expect(patchCalls).toContainEqual({ default_max_rework_attempts: 20 });
      });
      expect((await screen.findByTestId('project-rework-success')).textContent).toContain('20 consecutive rejections');
    });
  });
});
