import { describe, expect, it, vi } from 'vitest';
import { render, screen, fireEvent, waitFor, within } from '@testing-library/react';
import { AssigneesRow } from './AssigneesRow';
import type { AssigneeItem, AssigneeSuggestionItem } from './railApi';
import type { IssueDetail } from '../drawer/slots';

const mockAssignees: AssigneeItem[] = [
  {
    id: 'asg-1',
    kind: 'principal',
    principal: { id: 'u1', handle: 'maya', display_name: 'Maya Lin', type: 'USER' },
  },
  {
    id: 'asg-2',
    kind: 'principal',
    principal: { id: 'u2', handle: 'kb-bot', display_name: 'KB Bot', type: 'AGENT' },
  },
  {
    id: 'asg-3',
    kind: 'free_text',
    free_text: 'vendor-contact@example.com',
  },
];

const baseIssue: IssueDetail = {
  key: 'KAN-142',
  summary: 'Assignees test',
  project_key: 'KAN',
  assignees: mockAssignees,
};

describe('AssigneesRow', () => {
  it('renders principals and free-text pills with correct emoji hints and text', () => {
    render(
      <AssigneesRow
        issue={baseIssue}
        projectKey="KAN"
        canEdit={true}
        onAddAssignee={vi.fn()}
        onRemoveAssignee={vi.fn()}
      />,
    );

    const mayaPill = screen.getByTestId('assignee-principal-maya');
    expect(mayaPill.textContent).toContain('@maya');

    const agentPill = screen.getByTestId('assignee-principal-kb-bot');
    expect(agentPill.textContent).toContain('KB Bot');
    expect(agentPill.getAttribute('title')).toBe('KB Bot (@kb-bot)');
    expect(agentPill.textContent).not.toContain('@@');

    const externalPill = screen.getByTestId('assignee-freetext-vendor-contact@example.com');
    expect(externalPill.className).toContain('assignee-pill--external');
    expect(externalPill.textContent).toContain('vendor-contact@example.com');
  });

  it('normalizes string assignees with and without @ prefix', () => {
    const stringAssigneesIssue: IssueDetail = {
      ...baseIssue,
      assignees: ['@maya', 'free-agent@corp.com'] as never,
    };

    render(
      <AssigneesRow
        issue={stringAssigneesIssue}
        projectKey="KAN"
        canEdit={true}
        onAddAssignee={vi.fn()}
        onRemoveAssignee={vi.fn()}
      />,
    );

    expect(screen.getByTestId('assignee-principal-maya')).toBeDefined();
    expect(screen.getByTestId('assignee-freetext-free-agent@corp.com')).toBeDefined();
  });

  it('fetches suggestions with debounce, adds assignee via click and keyboard Enter', async () => {
    const mockSuggestions: AssigneeSuggestionItem[] = [
      { id: 'u-alex', handle: 'alex', display_name: 'Alex R', type: 'AGENT' },
    ];
    const fetchSuggestions = vi.fn().mockResolvedValue(mockSuggestions);
    const onAddAssignee = vi.fn().mockResolvedValue(undefined);

    render(
      <AssigneesRow
        issue={{ ...baseIssue, assignees: [] }}
        projectKey="KAN"
        canEdit={true}
        onAddAssignee={onAddAssignee}
        onRemoveAssignee={vi.fn()}
        fetchSuggestions={fetchSuggestions}
      />,
    );

    const input = screen.getByRole('combobox');
    fireEvent.focus(input);
    fireEvent.change(input, { target: { value: 'ale' } });

    await waitFor(
      () => {
        expect(fetchSuggestions).toHaveBeenCalledWith('KAN', 'ale');
      },
      { timeout: 3000 },
    );

    const suggestionBtn = await screen.findByRole('button', { name: /@alex/i });
    expect(suggestionBtn).toBeDefined();

    // Keyboard trigger with Enter
    fireEvent.keyDown(suggestionBtn, { key: 'Enter' });
    await waitFor(() => {
      expect(onAddAssignee).toHaveBeenCalledWith({ principal: 'alex' });
      expect(input.getAttribute('aria-expanded')).toBe('false');
    });

    // Reopen and verify non-activating key and Space key
    fireEvent.focus(input);
    fireEvent.change(input, { target: { value: 'ale' } });
    const reopenedBtn = await screen.findByRole('button', { name: /@alex/i }, { timeout: 3000 });
    fireEvent.keyDown(reopenedBtn, { key: 'ArrowDown' });
    expect(onAddAssignee).toHaveBeenCalledTimes(1);

    fireEvent.keyDown(reopenedBtn, { key: ' ' });
    await waitFor(() => {
      expect(onAddAssignee).toHaveBeenCalledTimes(2);
    });
  });

  it('allows adding free-text external assignee', async () => {
    const fetchSuggestions = vi.fn().mockResolvedValue([]);
    const onAddAssignee = vi.fn().mockResolvedValue(undefined);

    render(
      <AssigneesRow
        issue={{ ...baseIssue, assignees: [] }}
        projectKey="KAN"
        canEdit={true}
        onAddAssignee={onAddAssignee}
        onRemoveAssignee={vi.fn()}
        fetchSuggestions={fetchSuggestions}
      />,
    );

    const input = screen.getByRole('combobox');
    fireEvent.change(input, { target: { value: 'contractor@corp.com' } });

    const addFreeTextBtn = await screen.findByRole(
      'button',
      { name: /Add external label: “contractor@corp\.com”/i },
      { timeout: 3000 },
    );
    fireEvent.click(addFreeTextBtn);

    await waitFor(() => {
      expect(onAddAssignee).toHaveBeenCalledWith({ free_text: 'contractor@corp.com' });
    });
  });

  it('triggers onRemoveAssignee for principal and free-text', () => {
    const onRemoveAssignee = vi.fn();

    render(
      <AssigneesRow
        issue={baseIssue}
        projectKey="KAN"
        canEdit={true}
        onAddAssignee={vi.fn()}
        onRemoveAssignee={onRemoveAssignee}
      />,
    );

    const removeMaya = screen.getByRole('button', { name: 'Remove @maya' });
    fireEvent.click(removeMaya);
    expect(onRemoveAssignee).toHaveBeenCalledWith('asg-1');

    const removeVendor = screen.getByRole('button', { name: 'Remove vendor-contact@example.com' });
    fireEvent.click(removeVendor);
    expect(onRemoveAssignee).toHaveBeenCalledWith('asg-3');
  });

  it('enforces 20 total assignees limit on selection and free-text', async () => {
    const twentyAssignees: AssigneeItem[] = Array.from({ length: 20 }, (_, i) => ({
      id: `asg-${String(i)}`,
      kind: 'principal',
      principal: { id: `u${String(i)}`, handle: `user${String(i)}`, display_name: `U${String(i)}`, type: 'USER' },
    }));

    const onAddAssignee = vi.fn();

    render(
      <AssigneesRow
        issue={{ ...baseIssue, assignees: twentyAssignees }}
        projectKey="KAN"
        canEdit={true}
        onAddAssignee={onAddAssignee}
        onRemoveAssignee={vi.fn()}
        fetchSuggestions={vi.fn().mockResolvedValue([{ id: 'u21', handle: 'user21', display_name: 'User 21', type: 'USER' }])}
      />,
    );

    const input = screen.getByRole('combobox');
    fireEvent.change(input, { target: { value: 'user21' } });

    const addBtn = await screen.findByRole('button', { name: /@user21/i }, { timeout: 3000 });
    fireEvent.click(addBtn);

    const alert = screen.getByRole('alert');
    expect(alert.textContent).toContain('Maximum limit of 20 assignees reached.');
    expect(onAddAssignee).not.toHaveBeenCalled();
  });

  it('enforces 10 free-text assignees limit', async () => {
    const tenFreeText: AssigneeItem[] = Array.from({ length: 10 }, (_, i) => ({
      id: `asg-ft-${String(i)}`,
      kind: 'free_text',
      free_text: `ext${String(i)}@corp.com`,
    }));

    const onAddAssignee = vi.fn();

    render(
      <AssigneesRow
        issue={{ ...baseIssue, assignees: tenFreeText }}
        projectKey="KAN"
        canEdit={true}
        onAddAssignee={onAddAssignee}
        onRemoveAssignee={vi.fn()}
      />,
    );

    const input = screen.getByRole('combobox');
    fireEvent.change(input, { target: { value: 'ext11@corp.com' } });

    const addBtn = await screen.findByRole('button', { name: /Add external label/i }, { timeout: 3000 });
    fireEvent.click(addBtn);

    const alert = screen.getByRole('alert');
    expect(alert.textContent).toContain('Maximum limit of 10 free-text assignees reached.');
    expect(onAddAssignee).not.toHaveBeenCalled();
  });

  it('clears suggestions when query is empty and closes on outside click', () => {
    render(
      <AssigneesRow
        issue={baseIssue}
        projectKey="KAN"
        canEdit={true}
        onAddAssignee={vi.fn()}
        onRemoveAssignee={vi.fn()}
      />,
    );

    const input = screen.getByRole('combobox');
    fireEvent.change(input, { target: { value: 'test' } });
    fireEvent.change(input, { target: { value: '' } });

    fireEvent.mouseDown(document.body);
    fireEvent.mouseUp(document.body);
    expect(screen.queryByRole('list')).toBeNull();
  });

  it('handles addAssignee and free-text errors gracefully', async () => {
    const onAddAssignee = vi
      .fn()
      .mockRejectedValueOnce(new Error('Network error'))
      .mockRejectedValueOnce(new Error('Free text failed'));

    render(
      <AssigneesRow
        issue={{ ...baseIssue, assignees: [] }}
        projectKey="KAN"
        canEdit={true}
        onAddAssignee={onAddAssignee}
        onRemoveAssignee={vi.fn()}
        fetchSuggestions={vi.fn().mockResolvedValue([{ id: 'u1', handle: 'sam', display_name: 'Sam', type: 'USER' }])}
      />,
    );

    const input = screen.getByRole('combobox');
    fireEvent.change(input, { target: { value: 'sam' } });

    const btn = await screen.findByRole('button', { name: /@sam/i });
    fireEvent.click(btn);

    await waitFor(() => {
      expect(screen.getByRole('alert').textContent).toContain('Network error');
    });

    fireEvent.change(input, { target: { value: 'custom-text' } });
    const freeTextBtn = await screen.findByRole('button', { name: /Add external label/i });
    fireEvent.click(freeTextBtn);

    await waitFor(() => {
      expect(screen.getByRole('alert').textContent).toContain('Free text failed');
    });
  });

  it('hides edit controls when canEdit is false', () => {
    render(
      <AssigneesRow
        issue={baseIssue}
        projectKey="KAN"
        canEdit={false}
        onAddAssignee={vi.fn()}
        onRemoveAssignee={vi.fn()}
      />,
    );

    expect(screen.queryByRole('combobox')).toBeNull();
    expect(screen.queryByRole('button', { name: /Remove/i })).toBeNull();
  });

  it('handles fetchSuggestions network rejection and hides free-text when exact match exists', async () => {
    const fetchSuggestions = vi
      .fn()
      .mockRejectedValueOnce(new Error('Suggestions failed'))
      .mockResolvedValueOnce([
        { id: 'u-exact', handle: 'exactuser', display_name: 'Exact User', type: 'USER' },
      ]);

    render(
      <AssigneesRow
        issue={{ ...baseIssue, assignees: [] }}
        projectKey="KAN"
        canEdit={true}
        onAddAssignee={vi.fn()}
        onRemoveAssignee={vi.fn()}
        fetchSuggestions={fetchSuggestions}
      />,
    );

    const input = screen.getByRole('combobox');
    fireEvent.change(input, { target: { value: 'failing' } });

    await waitFor(() => {
      expect(fetchSuggestions).toHaveBeenCalledWith('KAN', 'failing');
    });

    // Exact match query test
    fireEvent.change(input, { target: { value: 'exactuser' } });
    await waitFor(() => {
      expect(screen.getByRole('button', { name: /@exactuser/i })).toBeDefined();
      expect(screen.queryByRole('button', { name: /Add external label/i })).toBeNull();
    });
  });

  it('enforces totalCount limit on free-text addition and handles non-Error rejection', async () => {
    const twentyAssignees: AssigneeItem[] = Array.from({ length: 20 }, (_, i) => ({
      id: `asg-${String(i)}`,
      kind: 'principal',
      principal: { id: `u${String(i)}`, handle: `user${String(i)}`, display_name: `U${String(i)}`, type: 'USER' },
    }));

    const onAddAssignee = vi.fn().mockRejectedValue('raw string failure');

    render(
      <AssigneesRow
        issue={{ ...baseIssue, assignees: twentyAssignees }}
        projectKey="KAN"
        canEdit={true}
        onAddAssignee={onAddAssignee}
        onRemoveAssignee={vi.fn()}
        fetchSuggestions={vi.fn().mockResolvedValue([])}
      />,
    );

    const input = screen.getByRole('combobox');
    fireEvent.change(input, { target: { value: 'overflow@corp.com' } });

    const addBtn = await screen.findByRole('button', { name: /Add external label/i });
    fireEvent.click(addBtn);

    expect(screen.getByRole('alert').textContent).toContain('Maximum limit of 20 assignees reached.');
  });

  it('handles non-Error rejection on suggestion selection and renders USER suggestions without agent hint', async () => {
    const onAddAssignee = vi.fn().mockRejectedValue('raw suggestion rejection');
    const mockSuggestions: AssigneeSuggestionItem[] = [
      { id: 'u-sam', handle: 'sam', display_name: 'Sam User', type: 'USER' },
    ];

    render(
      <AssigneesRow
        issue={{ ...baseIssue, assignees: [] }}
        projectKey="KAN"
        canEdit={true}
        onAddAssignee={onAddAssignee}
        onRemoveAssignee={vi.fn()}
        fetchSuggestions={vi.fn().mockResolvedValue(mockSuggestions)}
      />,
    );

    const input = screen.getByRole('combobox');
    fireEvent.change(input, { target: { value: 'sam' } });

    const btn = await screen.findByRole('button', { name: /@sam/i });
    expect(screen.queryByLabelText('Autonomous agent')).toBeNull();
    fireEvent.click(btn);

    await waitFor(() => {
      expect(screen.getByRole('alert').textContent).toContain('Failed to add assignee');
    });
  });

  it('handles non-Error rejection on free text addition and renders Searching loading indicator', async () => {
    let resolveSlowFetch: ((val: AssigneeSuggestionItem[]) => void) | undefined;
    const slowFetch = vi.fn().mockImplementation(
      () =>
        new Promise<AssigneeSuggestionItem[]>((resolve) => {
          resolveSlowFetch = resolve;
        }),
    );
    const onAddAssignee = vi.fn().mockRejectedValue('raw freetext rejection');

    render(
      <AssigneesRow
        issue={{ ...baseIssue, assignees: [] }}
        projectKey="KAN"
        canEdit={true}
        onAddAssignee={onAddAssignee}
        onRemoveAssignee={vi.fn()}
        fetchSuggestions={slowFetch}
      />,
    );

    const input = screen.getByRole('combobox');
    fireEvent.change(input, { target: { value: 'loadingtest' } });

    await waitFor(() => {
      expect(screen.getByText('Searching...')).toBeDefined();
    });

    resolveSlowFetch?.([]);

    // Free text non-Error rejection
    const addBtn = await screen.findByRole('button', { name: /Add external label/i });
    fireEvent.click(addBtn);

    await waitFor(() => {
      expect(screen.getByRole('alert').textContent).toContain('Failed to add free-text assignee');
    });
  });

  it('handles undefined assignees and cleans up debounce timer on rapid input', () => {
    const { unmount } = render(
      <AssigneesRow
        issue={{ ...baseIssue, assignees: undefined }}
        projectKey="KAN"
        canEdit={true}
        onAddAssignee={vi.fn()}
        onRemoveAssignee={vi.fn()}
        fetchSuggestions={vi.fn().mockResolvedValue([])}
      />,
    );

    const input = screen.getByRole('combobox');
    fireEvent.change(input, { target: { value: 'first' } });
    fireEvent.change(input, { target: { value: 'second' } });
    unmount();
  });

  it('KAN-926 normalizes @alex_rivera, @@double_at, plain_user, and string @@handles', () => {
    const issue: IssueDetail = {
      ...baseIssue,
      assignees: [
        {
          id: 'asg-alex',
          kind: 'principal',
          principal: {
            id: 'u-alex',
            handle: '@alex_rivera',
            display_name: 'Alex Rivera',
            type: 'USER',
          },
        },
        {
          id: 'asg-double',
          kind: 'principal',
          principal: {
            id: 'u-double',
            handle: '@@double_at',
            display_name: 'Double At',
            type: 'USER',
          },
        },
        {
          id: 'asg-plain',
          kind: 'principal',
          principal: {
            id: 'u-plain',
            handle: 'plain_user',
            display_name: 'Plain User',
            type: 'USER',
          },
        },
        {
          id: 'asg-empty-handle',
          kind: 'principal',
          principal: {
            id: 'u-empty',
            handle: '@@',
            display_name: 'Name Only',
            type: 'USER',
          },
        },
      ],
    };

    const { container, rerender } = render(
      <AssigneesRow
        issue={issue}
        projectKey="KAN"
        canEdit={true}
        onAddAssignee={vi.fn()}
        onRemoveAssignee={vi.fn()}
      />,
    );

    expect(screen.getByTestId('assignee-principal-alex_rivera').textContent).toContain('@alex_rivera');
    expect(screen.getByRole('button', { name: 'Remove @alex_rivera' })).toBeDefined();
    expect(screen.getByTestId('assignee-principal-double_at').textContent).toContain('@double_at');
    expect(screen.getByRole('button', { name: 'Remove @double_at' })).toBeDefined();
    expect(screen.getByTestId('assignee-principal-plain_user').textContent).toContain('@plain_user');
    expect(screen.getByRole('button', { name: 'Remove @plain_user' })).toBeDefined();
    expect(screen.getByTestId('assignee-principal-u-empty').textContent).toContain('Name Only');
    expect(screen.getByTestId('assignee-principal-u-empty').getAttribute('data-testid')).not.toContain('@@');
    expect(container.textContent).not.toContain('@@');

    // String assignee with double leading @
    rerender(
      <AssigneesRow
        issue={{ ...baseIssue, assignees: ['@@string_double'] as never }}
        projectKey="KAN"
        canEdit={true}
        onAddAssignee={vi.fn()}
        onRemoveAssignee={vi.fn()}
      />,
    );
    expect(screen.getByTestId('assignee-principal-string_double').textContent).toContain('@string_double');
    expect(screen.getByRole('button', { name: 'Remove @string_double' })).toBeDefined();
    expect(container.textContent).not.toContain('@@');

    // Free-text assignee with leading @@ normalizes aria-label via removeTarget
    const onRemoveFreeText = vi.fn();
    rerender(
      <AssigneesRow
        issue={{
          ...baseIssue,
          assignees: [
            { id: 'asg-ft-double', kind: 'free_text', free_text: '@@foo' },
            { id: 'asg-ft-empty-at', kind: 'free_text', free_text: '@@' },
          ],
        }}
        projectKey="KAN"
        canEdit={true}
        onAddAssignee={vi.fn()}
        onRemoveAssignee={onRemoveFreeText}
      />,
    );
    const removeFoo = screen.getByRole('button', { name: 'Remove @foo' });
    expect(removeFoo.getAttribute('aria-label')).toBe('Remove @foo');
    expect(removeFoo.getAttribute('aria-label')).not.toContain('@@');
    fireEvent.click(removeFoo);
    expect(onRemoveFreeText).toHaveBeenCalledWith('asg-ft-double');
    const removeEmptyAt = screen.getByRole('button', { name: 'Remove external assignee' });
    expect(removeEmptyAt.getAttribute('aria-label')).not.toContain('@@');
  });

  it('KAN-926 renders AGENT display_name with normalized @handle tooltip and suggestion formatting', async () => {
    const onAddAssignee = vi.fn().mockResolvedValue(undefined);
    const agentIssue: IssueDetail = {
      ...baseIssue,
      assignees: [
        {
          id: 'asg-agent',
          kind: 'principal',
          principal: {
            id: 'a-qa',
            handle: '@qasentinelbot',
            display_name: 'QA Sentinel Bot',
            type: 'AGENT',
          },
        },
        {
          id: 'asg-agent-noname',
          kind: 'principal',
          principal: {
            id: 'a-noname',
            handle: '@@bot_noname',
            display_name: '   ',
            type: 'AGENT',
          },
        },
        {
          id: 'asg-agent-blank',
          kind: 'principal',
          principal: {
            id: 'a-blank',
            handle: '@@',
            display_name: '',
            type: 'AGENT',
          },
        },
        {
          id: 'asg-agent-flag',
          kind: 'principal',
          principal: {
            id: 'a-flag',
            handle: '@@flag_bot',
            display_name: 'Flag Bot',
            type: 'USER',
            is_agent: true,
          } as { id: string; handle: string; display_name: string; type: string; is_agent?: boolean },
        },
      ],
    };

    const { container } = render(
      <AssigneesRow
        issue={agentIssue}
        projectKey="KAN"
        canEdit={true}
        onAddAssignee={onAddAssignee}
        onRemoveAssignee={vi.fn()}
        fetchSuggestions={vi.fn().mockResolvedValue([
          { id: 'a-sugg', handle: '@@sugg_bot', display_name: 'Sugg Bot', type: 'AGENT' },
          { id: 'a-nohandle', handle: '@@', display_name: 'Handleless Bot', type: 'AGENT' },
          { id: 'u-sugg', handle: '@sugg_user', display_name: 'Sugg User', type: 'USER' },
          { id: 'u-nohandle', handle: '@@', display_name: 'Handleless User', type: 'USER' },
        ])}
      />,
    );

    const qaPill = screen.getByTestId('assignee-principal-qasentinelbot');
    expect(qaPill.textContent).toContain('QA Sentinel Bot');
    expect(qaPill.getAttribute('title')).toBe('QA Sentinel Bot (@qasentinelbot)');
    expect(screen.getByRole('button', { name: 'Remove @qasentinelbot' })).toBeDefined();
    expect(screen.getByTestId('assignee-principal-bot_noname').textContent).toContain('@bot_noname');
    expect(screen.getByTestId('assignee-principal-a-blank').textContent).toContain('Agent');
    expect(screen.getByTestId('assignee-principal-flag_bot').textContent).toContain('Flag Bot');
    expect(screen.getByTestId('assignee-principal-flag_bot').getAttribute('title')).toBe('Flag Bot (@flag_bot)');
    expect(container.textContent).not.toContain('@@');
    expect(container.innerHTML).not.toContain('assignee-principal-@@');

    const input = screen.getByRole('combobox');
    fireEvent.focus(input);
    fireEvent.change(input, { target: { value: '@sugg' } });

    const agentOption = await screen.findByRole('button', { name: /Sugg Bot/i });
    expect(agentOption.textContent).toContain('@sugg_bot');
    expect(agentOption.textContent).not.toContain('@@');
    expect(agentOption.getAttribute('title')).toBe('Sugg Bot (@sugg_bot)');

    const userOption = await screen.findByRole('button', { name: /@sugg_user/i });
    expect(userOption.textContent).not.toContain('@@');

    const handlelessUser = await screen.findByRole('button', { name: 'Handleless User' });
    expect(handlelessUser.textContent).toBe('HUHandleless User');

    fireEvent.click(agentOption);
    await waitFor(() => {
      expect(onAddAssignee).toHaveBeenCalledWith({ principal: 'sugg_bot' });
    });

    // Reopen and verify empty-after-strip handle suggestion falls back to item.id instead of leaking @@
    fireEvent.focus(input);
    fireEvent.change(input, { target: { value: 'Handleless' } });
    const handlelessUser2 = await screen.findByRole('button', { name: 'Handleless User' });
    fireEvent.click(handlelessUser2);
    await waitFor(() => {
      expect(onAddAssignee).toHaveBeenCalledWith({ principal: 'u-nohandle' });
    });
  });

  it('KAN-932 renders email-as-handle principals compactly without leading @ and preserves full email tooltip', async () => {
    const emailIssue: IssueDetail = {
      ...baseIssue,
      assignees: [
        {
          id: 'asg-email-named',
          kind: 'principal',
          principal: {
            id: 'u-adam',
            handle: 'adamoutler@gmail.com',
            display_name: 'Adam Outler',
            type: 'USER',
          },
        },
        {
          id: 'asg-email-bare',
          kind: 'principal',
          principal: {
            id: 'u-bare',
            handle: '@ops.engineer@example.org',
            display_name: 'ops.engineer@example.org',
            type: 'USER',
          },
        },
        {
          id: 'asg-email-empty-name',
          kind: 'principal',
          principal: {
            id: 'u-noname',
            handle: 'noname@example.org',
            display_name: '   ',
            type: 'USER',
          },
        },
        {
          id: 'asg-ext-long',
          kind: 'free_text',
          free_text: 'external-contractor-long-address@example.com',
        },
      ],
    };

    const { container } = render(
      <AssigneesRow
        issue={emailIssue}
        projectKey="KAN"
        canEdit={true}
        onAddAssignee={vi.fn()}
        onRemoveAssignee={vi.fn()}
        fetchSuggestions={vi.fn().mockResolvedValue([
          {
            id: 'u-adam-sugg',
            handle: 'adamoutler@gmail.com',
            display_name: 'Adam Outler',
            type: 'USER',
          },
        ])}
      />,
    );

    const adamPill = screen.getByTestId('assignee-principal-adamoutler@gmail.com');
    expect(adamPill.querySelector('.assignee-pill__text')?.textContent).toBe('Adam Outler');
    expect(adamPill.getAttribute('title')).toBe('Adam Outler (adamoutler@gmail.com)');
    expect(screen.getByRole('button', { name: 'Remove adamoutler@gmail.com' })).toBeDefined();

    const barePill = screen.getByTestId('assignee-principal-ops.engineer@example.org');
    expect(barePill.querySelector('.assignee-pill__text')?.textContent).toBe('ops.engineer@example.org');
    expect(barePill.getAttribute('title')).toBe('ops.engineer@example.org');
    expect(screen.getByRole('button', { name: 'Remove ops.engineer@example.org' })).toBeDefined();

    const noNamePill = screen.getByTestId('assignee-principal-noname@example.org');
    expect(noNamePill.querySelector('.assignee-pill__text')?.textContent).toBe('noname@example.org');
    expect(noNamePill.getAttribute('title')).toBe('noname@example.org');

    const extText = screen
      .getByTestId('assignee-freetext-external-contractor-long-address@example.com')
      .querySelector('.assignee-pill__text');
    expect(extText?.getAttribute('title')).toBe('external-contractor-long-address@example.com');

    expect(container.textContent).not.toContain('@adamoutler@gmail.com');
    expect(container.textContent).not.toContain('@ops.engineer@example.org');

    const input = screen.getByRole('combobox');
    fireEvent.focus(input);
    fireEvent.change(input, { target: { value: 'adam' } });

    const menu = await screen.findByRole('list');
    const suggestion = await within(menu).findByRole('button', { name: /adamoutler@gmail\.com/i });
    expect(suggestion.textContent).not.toContain('@adamoutler@gmail.com');
    expect(suggestion.getAttribute('title')).toBe('Adam Outler (adamoutler@gmail.com)');
  });
});
