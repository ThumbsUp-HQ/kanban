import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor, act } from '@testing-library/react';
import React from 'react';
import { MemoryRouter } from 'react-router';
import {
  CreateProjectModal,
  suggestProjectIdentifier,
} from './CreateProjectModal';
import {
  ensureSessionCsrfToken,
  useSessionGuard,
} from '../auth/useSessionGuard';
import { pressTab } from '../../test/keyboardTabHelper';

function GuardProbe({ enabled = true }: { enabled?: boolean }) {
  const state = useSessionGuard(enabled);
  return <div data-testid="guard-status">{state.status}</div>;
}

describe('CreateProjectModal & useSessionGuard', () => {
  beforeEach(() => {
    document.cookie = '__Host-kb_csrf=; Max-Age=0; path=/';
    document.cookie = 'kb_csrf=; Max-Age=0; path=/';
    vi.restoreAllMocks();
  });

  it('suggestProjectIdentifier generates valid uppercase 2-10 char keys', () => {
    expect(suggestProjectIdentifier('')).toBe('');
    expect(suggestProjectIdentifier('Platform Security')).toBe('PLSE');
    expect(suggestProjectIdentifier('Ops')).toBe('OPS');
    expect(suggestProjectIdentifier('A')).toBe('A1');
    expect(suggestProjectIdentifier('123')).toBe('PRJ');
  });

  it('renders nothing when isOpen is false', () => {
    const { container } = render(
      <MemoryRouter>
        <CreateProjectModal isOpen={false} onClose={vi.fn()} />
      </MemoryRouter>,
    );
    expect(container.firstChild).toBeNull();
  });

  it('validates name and identifier, bootstraps CSRF token, posts to /api/v1/projects, and calls onCreated', async () => {
    const onClose = vi.fn();
    const onCreated = vi.fn();

    vi.spyOn(window, 'fetch').mockImplementation((input, init) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (url.includes('/api/v1/auth/session')) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              authenticated: true,
              csrf_token: 'csrf-tok-123',
            }),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          ),
        );
      }
      if (url.includes('/api/v1/projects') && init?.method === 'POST') {
        const headers = init.headers as Record<string, string>;
        expect(headers['X-CSRF-Token']).toBe('csrf-tok-123');
        return Promise.resolve(
          new Response(
            JSON.stringify({
              id: 'proj-1',
              identifier: 'SECOPS',
              name: 'Security Operations',
              description_markdown: 'Hardened project',
              modules_enabled: true,
            }),
            { status: 201, headers: { 'Content-Type': 'application/json' } },
          ),
        );
      }
      return Promise.resolve(new Response(null, { status: 404 }));
    });

    render(
      <MemoryRouter>
        <CreateProjectModal
          isOpen={true}
          onClose={onClose}
          onCreated={onCreated}
        />
      </MemoryRouter>,
    );

    const nameInput = screen.getByLabelText('Project Name');
    const idInput = screen.getByLabelText('Project Key', { selector: 'input' });
    const descInput = screen.getByLabelText('Description (Markdown)');

    // Auto-derived identifier from name
    fireEvent.change(nameInput, { target: { value: 'Security Operations' } });
    expect((idInput as HTMLInputElement).value).toBe('SEOP');

    // Manual identifier override
    fireEvent.change(idInput, { target: { value: 'secops' } });
    expect((idInput as HTMLInputElement).value).toBe('SECOPS');

    // Name change when identifier is touched leaves manual identifier untouched
    fireEvent.change(nameInput, { target: { value: 'Security Operations Updated' } });
    expect((idInput as HTMLInputElement).value).toBe('SECOPS');

    fireEvent.change(descInput, { target: { value: 'Hardened project' } });

    fireEvent.click(screen.getByTestId('create-project-submit'));

    await waitFor(() => {
      expect(onCreated).toHaveBeenCalledWith(
        expect.objectContaining({
          identifier: 'SECOPS',
          name: 'Security Operations',
        }),
      );
    });
    expect(onClose).toHaveBeenCalled();
  });

  it('shows validation errors and API error details cleanly', async () => {
    const onClose = vi.fn();
    vi.spyOn(window, 'fetch').mockImplementation((input) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (url.includes('/api/v1/auth/session')) {
        return Promise.resolve(
          new Response(JSON.stringify({ csrf_token: 'tok-999' }), { status: 200 }),
        );
      }
      return Promise.resolve(
        new Response(
          JSON.stringify({ detail: 'Project identifier already exists' }),
          { status: 409, headers: { 'Content-Type': 'application/json' } },
        ),
      );
    });

    render(
      <MemoryRouter>
        <CreateProjectModal isOpen={true} onClose={onClose} />
      </MemoryRouter>,
    );

    const form = screen.getByTestId('create-project-submit').closest('form');
    expect(form).not.toBeNull();
    if (form) {
      fireEvent.submit(form);
    }
    expect(screen.getByTestId('create-project-error').textContent).toContain(
      'Project name is required.',
    );

    const nameInput = screen.getByLabelText('Project Name');
    const idInput = screen.getByLabelText('Project Key', { selector: 'input' });
    fireEvent.change(nameInput, { target: { value: 'Valid Name' } });
    fireEvent.change(idInput, { target: { value: '1' } });
    if (form) {
      fireEvent.submit(form);
    }
    expect(screen.getByTestId('create-project-error').textContent).toContain(
      'Identifier must be 2-10 uppercase characters',
    );

    fireEvent.change(idInput, { target: { value: 'DUPE' } });
    if (form) {
      fireEvent.submit(form);
    }

    await waitFor(() => {
      expect(screen.getByTestId('create-project-error').textContent).toContain(
        'Project identifier already exists',
      );
    });

    // Non-Escape key does not close
    fireEvent.keyDown(window, { key: 'Tab' });
    expect(onClose).not.toHaveBeenCalled();

    // Close on Escape and scrim click
    fireEvent.keyDown(window, { key: 'Escape' });
    expect(onClose).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByTestId('create-project-scrim'));
    expect(onClose).toHaveBeenCalledTimes(2);
  });

  it('ensureSessionCsrfToken reads existing cookie when present and handles 404/network error gracefully', async () => {
    document.cookie = 'kb_csrf=existing-cookie-token; path=/';
    const token = await ensureSessionCsrfToken();
    expect(token).toBe('existing-cookie-token');

    document.cookie = 'kb_csrf=; Max-Age=0; path=/';
    vi.spyOn(window, 'fetch').mockResolvedValueOnce(new Response(null, { status: 404 }));
    expect(await ensureSessionCsrfToken()).toBeNull();

    vi.spyOn(window, 'fetch').mockRejectedValueOnce(new Error('Offline'));
    expect(await ensureSessionCsrfToken()).toBeNull();
  });

  it('useSessionGuard redirects to /setup when initialized is false and /login when authenticated is false', async () => {
    vi.spyOn(window, 'fetch').mockImplementation((input) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (url.includes('/api/v1/setup/status')) {
        return Promise.resolve(
          new Response(JSON.stringify({ initialized: false }), { status: 200 }),
        );
      }
      return Promise.resolve(new Response(null, { status: 404 }));
    });

    const { unmount } = render(
      <MemoryRouter initialEntries={['/']}>
        <GuardProbe />
      </MemoryRouter>,
    );

    await waitFor(() => {
      expect(screen.getByTestId('guard-status').textContent).toBe('redirecting');
    });
    unmount();

    vi.spyOn(window, 'fetch').mockImplementation((input) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (url.includes('/api/v1/setup/status')) {
        return Promise.resolve(
          new Response(JSON.stringify({ initialized: true }), { status: 200 }),
        );
      }
      if (url.includes('/api/v1/auth/session')) {
        return Promise.resolve(
          new Response(
            JSON.stringify({ authenticated: false, csrf_token: 'pre-csrf' }),
            { status: 200 },
          ),
        );
      }
      return Promise.resolve(new Response(null, { status: 404 }));
    });

    render(
      <MemoryRouter initialEntries={['/']}>
        <GuardProbe />
      </MemoryRouter>,
    );

    await waitFor(() => {
      expect(screen.getByTestId('guard-status').textContent).toBe('redirecting');
    });
  });

  it('useSessionGuard sets authenticated when session is active and redirects when mfa_pending is true', async () => {
    vi.spyOn(window, 'fetch').mockImplementation((input) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (url.includes('/api/v1/setup/status')) {
        return Promise.resolve(
          new Response(JSON.stringify({ initialized: true }), { status: 200 }),
        );
      }
      if (url.includes('/api/v1/auth/session')) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              authenticated: true,
              mfa_pending: true,
              principal_id: 'p-1',
              workspace_id: 'w-1',
              aal_level: 1,
              csrf_token: 'tok-mfa',
            }),
            { status: 200 },
          ),
        );
      }
      return Promise.resolve(new Response(null, { status: 404 }));
    });

    const { unmount } = render(
      <MemoryRouter initialEntries={['/']}>
        <GuardProbe />
      </MemoryRouter>,
    );

    await waitFor(() => {
      expect(screen.getByTestId('guard-status').textContent).toBe('redirecting');
    });
    unmount();

    vi.spyOn(window, 'fetch').mockImplementation((input) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (url.includes('/api/v1/setup/status')) {
        return Promise.resolve(
          new Response(JSON.stringify({ initialized: true }), { status: 200 }),
        );
      }
      if (url.includes('/api/v1/auth/session')) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              authenticated: true,
              mfa_pending: false,
              principal_id: 'p-1',
              workspace_id: 'w-1',
              aal_level: 2,
              csrf_token: 'tok-ok',
            }),
            { status: 200 },
          ),
        );
      }
      return Promise.resolve(new Response(null, { status: 404 }));
    });

    render(
      <MemoryRouter initialEntries={['/']}>
        <GuardProbe />
      </MemoryRouter>,
    );

    await waitFor(() => {
      expect(screen.getByTestId('guard-status').textContent).toBe('authenticated');
    });
  });

  it('renders skip culturally loaded sequence numbers checkbox and includes it in POST payload', async () => {
    const onClose = vi.fn();
    const onCreated = vi.fn();
    let sentPayload: Record<string, unknown> | null = null;

    vi.spyOn(window, 'fetch').mockImplementation((input, init) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (url.includes('/api/v1/auth/session')) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              authenticated: true,
              csrf_token: 'csrf-tok-456',
            }),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          ),
        );
      }
      if (url.includes('/api/v1/projects') && init?.method === 'POST') {
        sentPayload = typeof init.body === 'string'
          ? (JSON.parse(init.body) as Record<string, unknown>)
          : null;
        return Promise.resolve(
          new Response(
            JSON.stringify({
              id: 'proj-safe-seq',
              identifier: 'SAFE',
              name: 'Safe Sequences Project',
              description_markdown: 'No loaded numbers',
              modules_enabled: true,
              skip_loaded_sequence_numbers: true,
            }),
            { status: 201, headers: { 'Content-Type': 'application/json' } },
          ),
        );
      }
      return Promise.resolve(new Response(null, { status: 404 }));
    });

    render(
      <MemoryRouter>
        <CreateProjectModal
          isOpen={true}
          onClose={onClose}
          onCreated={onCreated}
        />
      </MemoryRouter>,
    );

    const nameInput = screen.getByLabelText('Project Name');
    fireEvent.change(nameInput, { target: { value: 'Safe Sequences Project' } });
    const idInput = screen.getByLabelText('Project Key', { selector: 'input' });
    fireEvent.change(idInput, { target: { value: 'SAFE' } });

    const skipCheckbox = screen.getByTestId<HTMLInputElement>('create-project-skip-loaded-seq');
    expect(skipCheckbox).toBeDefined();
    expect(skipCheckbox.checked).toBe(false);

    // Toggle checkbox on
    fireEvent.click(skipCheckbox);
    expect(skipCheckbox.checked).toBe(true);

    const modulesCheckbox = screen.getByLabelText<HTMLInputElement>('Enable project modules');
    expect(modulesCheckbox.checked).toBe(true);
    fireEvent.click(modulesCheckbox);
    expect(modulesCheckbox.checked).toBe(false);

    fireEvent.click(screen.getByTestId('create-project-submit'));

    await waitFor(() => {
      expect(onCreated).toHaveBeenCalledWith(
        expect.objectContaining({
          identifier: 'SAFE',
          name: 'Safe Sequences Project',
          skip_loaded_sequence_numbers: true,
        }),
      );
    });

    expect(sentPayload).toEqual({
      name: 'Safe Sequences Project',
      identifier: 'SAFE',
      description_markdown: '',
      modules_enabled: false,
      skip_loaded_sequence_numbers: true,
      icon_type: 'letters',
    });
    expect(onClose).toHaveBeenCalled();
  });

  it('handles error response variants, modal buttons, and outside router context', async () => {
    const onClose = vi.fn();
    let errorMode: 'nested' | 'generic' | 'reject' = 'nested';

    vi.spyOn(window, 'fetch').mockImplementation((input) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (url.includes('/api/v1/auth/session')) {
        return Promise.resolve(new Response(JSON.stringify({ csrf_token: 'csrf-1' }), { status: 200 }));
      }
      if (url.includes('/api/v1/projects')) {
        if (errorMode === 'nested') {
          return Promise.resolve(
            new Response(
              JSON.stringify({ detail: { detail: 'Nested detail error' } }),
              { status: 422, headers: { 'Content-Type': 'application/json' } },
            ),
          );
        }
        if (errorMode === 'generic') {
          return Promise.resolve(new Response('Server error', { status: 500 }));
        }
        return Promise.reject(new Error('network failure'));
      }
      return Promise.resolve(new Response(null, { status: 404 }));
    });

    const { unmount } = render(
      <CreateProjectModal isOpen={true} onClose={onClose} />,
    );

    fireEvent.change(screen.getByLabelText('Project Name'), { target: { value: 'Err Proj' } });
    fireEvent.click(screen.getByTestId('create-project-submit'));

    await waitFor(() => {
      expect(screen.getByTestId('create-project-error').textContent).toBe('Nested detail error');
    });

    // 2. Generic HTTP status error
    errorMode = 'generic';
    fireEvent.click(screen.getByTestId('create-project-submit'));
    await waitFor(() => {
      expect(screen.getByTestId('create-project-error').textContent).toBe(
        'Failed to create project (HTTP 500)',
      );
    });

    // 3. Network error throw
    errorMode = 'reject';
    fireEvent.click(screen.getByTestId('create-project-submit'));
    await waitFor(() => {
      expect(screen.getByTestId('create-project-error').textContent).toBe('network failure');
    });

    // 4. Click inside modal dialog does not trigger close
    fireEvent.click(screen.getByTestId('create-project-modal'));
    expect(onClose).not.toHaveBeenCalled();

    // 5. Close button '✕' triggers close
    fireEvent.click(screen.getByLabelText('Close create project modal'));
    expect(onClose).toHaveBeenCalledTimes(1);

    unmount();

    // 6. Suggest project identifier branch where name has single word
    expect(suggestProjectIdentifier('Testing')).toBe('TESTI');
  });

  it('pre-checks skip loaded sequences from workspace settings and omits field if untouched', async () => {
    let sentPayload: Record<string, unknown> | null = null;
    vi.spyOn(window, 'fetch').mockImplementation((input, init) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (url.includes('/api/v1/admin/workspace-settings')) {
        return Promise.resolve(
          new Response(
            JSON.stringify({ default_skip_loaded_sequence_numbers: true }),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          ),
        );
      }
      if (url.includes('/api/v1/auth/session')) {
        return Promise.resolve(
          new Response(JSON.stringify({ csrf_token: 'csrf-tok' }), { status: 200 }),
        );
      }
      if (url.includes('/api/v1/projects') && init?.method === 'POST') {
        sentPayload = typeof init.body === 'string'
          ? (JSON.parse(init.body) as Record<string, unknown>)
          : null;
        return Promise.resolve(
          new Response(
            JSON.stringify({
              id: 'p-1',
              identifier: 'INHR',
              name: 'Inherited Project',
            }),
            { status: 201, headers: { 'Content-Type': 'application/json' } },
          ),
        );
      }
      return Promise.resolve(new Response(null, { status: 404 }));
    });

    render(
      <MemoryRouter>
        <CreateProjectModal isOpen={true} onClose={vi.fn()} onCreated={vi.fn()} />
      </MemoryRouter>,
    );

    const nameInput = screen.getByLabelText('Project Name');
    fireEvent.change(nameInput, { target: { value: 'Inherited Project' } });

    const checkbox = await screen.findByTestId<HTMLInputElement>('create-project-skip-loaded-seq');
    // Hydrated from workspace settings
    await waitFor(() => {
      expect(checkbox.checked).toBe(true);
    });

    fireEvent.click(screen.getByTestId('create-project-submit'));

    await waitFor(() => {
      expect(sentPayload).not.toBeNull();
      // Since user did not touch the checkbox, it must be omitted so backend inherits workspace settings
      expect(sentPayload?.skip_loaded_sequence_numbers).toBeUndefined();
    });
  });

  it('covers missing csrfToken, non-Error throw, and omitted onCreated callback', async () => {
    const onClose = vi.fn();
    vi.spyOn(window, 'fetch').mockImplementation((input, init) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (url.includes('/api/v1/auth/session')) {
        return Promise.resolve(new Response(JSON.stringify({ authenticated: true }), { status: 200 }));
      }
      if (url.includes('/api/v1/projects') && init?.method === 'POST') {
        const headers = init.headers as Record<string, string>;
        expect(headers['X-CSRF-Token']).toBeUndefined();
        return Promise.resolve(
          new Response(
            JSON.stringify({
              id: 'p-no-csrf',
              identifier: 'NOCSRF',
              name: 'No CSRF Project',
            }),
            { status: 201, headers: { 'Content-Type': 'application/json' } },
          ),
        );
      }
      return Promise.resolve(new Response(null, { status: 404 }));
    });

    render(
      <MemoryRouter>
        <CreateProjectModal isOpen={true} onClose={onClose} />
      </MemoryRouter>,
    );

    fireEvent.change(screen.getByLabelText('Project Name'), { target: { value: 'No CSRF Project' } });
    fireEvent.click(screen.getByTestId('create-project-submit'));

    await waitFor(() => {
      expect(onClose).toHaveBeenCalled();
    });
  });

  it('handles non-Error throw in submission catch block', async () => {
    vi.spyOn(window, 'fetch').mockImplementation((input, init) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (url.includes('/api/v1/admin/workspace-settings')) {
        return Promise.resolve(new Response(JSON.stringify({ default_skip_loaded_sequence_numbers: false }), { status: 200 }));
      }
      if (url.includes('/api/v1/auth/session')) {
        return Promise.resolve(new Response(JSON.stringify({ csrf_token: 'csrf' }), { status: 200 }));
      }
      if (url.includes('/api/v1/projects') && init?.method === 'POST') {
        // eslint-disable-next-line @typescript-eslint/prefer-promise-reject-errors
        return Promise.reject('raw network failure string');
      }
      return Promise.resolve(new Response(null, { status: 404 }));
    });

    render(
      <MemoryRouter>
        <CreateProjectModal isOpen={true} onClose={vi.fn()} />
      </MemoryRouter>,
    );

    fireEvent.change(screen.getByLabelText('Project Name'), { target: { value: 'Fail Project' } });
    fireEvent.click(screen.getByTestId('create-project-submit'));

    await waitFor(() => {
      expect(screen.getByRole('alert').textContent).toContain('Could not create project.');
    });
  });

  it('renders Agent-Safe Sequence Numbering help hint with default value (KAN-394)', () => {
    vi.spyOn(window, 'fetch').mockImplementation((input) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (url.includes('/api/v1/admin/workspace-settings')) {
        return Promise.resolve(new Response(JSON.stringify({ default_skip_loaded_sequence_numbers: true }), { status: 200 }));
      }
      return Promise.resolve(new Response(null, { status: 404 }));
    });

    render(
      <MemoryRouter>
        <CreateProjectModal isOpen={true} onClose={vi.fn()} />
      </MemoryRouter>,
    );

    const hintTrigger = screen.getByTestId('create-proj-skip-seq-help');
    expect(hintTrigger).toBeDefined();
    fireEvent.click(hintTrigger);

    const popover = screen.getByTestId('create-proj-skip-seq-help-popover');
    expect(popover.textContent).toContain('Default:');
    expect(popover.textContent).toContain('Enabled (true)');
  });

  describe('Project Key FieldHelpHint (KAN-503)', () => {
    it('renders FieldHelpHint for Project Key with validValues and doc link', () => {
      render(
        <MemoryRouter>
          <CreateProjectModal isOpen={true} onClose={vi.fn()} />
        </MemoryRouter>,
      );

      const trigger = screen.getByTestId('create-project-key-help');
      expect(trigger).toBeDefined();
      expect(trigger.getAttribute('aria-label')).toBe('Help for Project Key');
      expect(trigger.getAttribute('tabindex')).toBe('-1');

      // Click opens the popover (non-tabbable trigger)
      fireEvent.click(trigger);

      const popover = screen.getByTestId('create-project-key-help-popover');
      expect(popover).toBeDefined();
      expect(popover.getAttribute('role')).toBe('region');
      expect(popover.textContent).toContain('Project Key');
      expect(popover.textContent).toContain(
        'Uppercase alphanumeric prefix used for all work item keys (e.g. KAN-123).',
      );
      expect(popover.textContent).toContain('2 to 10 uppercase characters starting with a letter');

      const docLink = popover.querySelector('a');
      expect(docLink).not.toBeNull();
      expect(docLink?.getAttribute('href')).toBe('/docs/studio-configuration-reference#project-studio-configuration-table');
      expect(docLink?.textContent).toContain('More info');
    });

    it('dismisses popover on Escape key and restores focus to control without closing modal', () => {
      const onClose = vi.fn();
      render(
        <MemoryRouter>
          <CreateProjectModal isOpen={true} onClose={onClose} />
        </MemoryRouter>,
      );

      const trigger = screen.getByTestId('create-project-key-help');
      act(() => {
        fireEvent.click(trigger);
      });

      expect(screen.queryByTestId('create-project-key-help-popover')).not.toBeNull();

      // Escape should dismiss popover and keep focus inside modal without closing modal
      act(() => {
        fireEvent.keyDown(trigger, { key: 'Escape' });
      });

      expect(screen.queryByTestId('create-project-key-help-popover')).toBeNull();
      expect(onClose).not.toHaveBeenCalled();
    });

    it('renders in Light and Dark themes with zero inline style violations', () => {
      // 1. Light Theme
      document.documentElement.removeAttribute('data-theme');
      const { unmount } = render(
        <MemoryRouter>
          <CreateProjectModal isOpen={true} onClose={vi.fn()} />
        </MemoryRouter>,
      );

      const lightTrigger = screen.getByTestId('create-project-key-help');
      expect(lightTrigger.style.length).toBe(0);

      fireEvent.click(lightTrigger);
      const lightPopover = screen.getByTestId('create-project-key-help-popover');
      expect(lightPopover.style.color).toBe('');
      expect(lightPopover.style.backgroundColor).toBe('');
      unmount();

      // 2. Dark Theme
      document.documentElement.setAttribute('data-theme', 'dark');
      render(
        <MemoryRouter>
          <CreateProjectModal isOpen={true} onClose={vi.fn()} />
        </MemoryRouter>,
      );

      const darkTrigger = screen.getByTestId('create-project-key-help');
      expect(darkTrigger.style.length).toBe(0);

      fireEvent.click(darkTrigger);
      const darkPopover = screen.getByTestId('create-project-key-help-popover');
      expect(darkPopover.style.color).toBe('');
      expect(darkPopover.style.backgroundColor).toBe('');

      document.documentElement.removeAttribute('data-theme');
    });

    it('verifies CSS rules in CreateProjectModal.css for layout, gap, themes, and mobile responsiveness', async () => {
      const fs = await import('fs');
      const path = await import('path');
      const cssPath = path.resolve(__dirname, 'CreateProjectModal.css');
      const css = fs.readFileSync(cssPath, 'utf8');

      // Theme rules
      expect(css).toContain(':root');
      expect(css).toContain('[data-theme="dark"]');
      expect(css).toContain('@media (prefers-color-scheme: dark)');

      // Label row and gap
      expect(css).toContain('.kb-create-project-label-row');
      expect(css).toContain('gap: 6px;');

      // Mobile responsiveness
      expect(css).toContain('@media (max-width: 480px)');
      expect(css).toContain('.kb-create-project-dialog');

      // Zero em-dashes or en-dashes
      expect(css).not.toContain('\u2014');
      expect(css).not.toContain('\u2013');
    });

    it('blocks sloppy highlight drag onto scrim while allowing subsequent clean scrim click (KAN-559)', () => {
      const onClose = vi.fn();
      render(
        <MemoryRouter>
          <CreateProjectModal isOpen={true} onClose={onClose} />
        </MemoryRouter>,
      );

      const scrim = screen.getByTestId('create-project-scrim');
      const nameInput = screen.getByLabelText<HTMLInputElement>('Project Name');
      fireEvent.change(nameInput, { target: { value: 'Security Architecture' } });

      // Sloppy drag starting inside input and releasing on scrim
      fireEvent.pointerDown(nameInput, { button: 0 });
      fireEvent.mouseDown(nameInput, { button: 0 });
      fireEvent.pointerUp(scrim, { button: 0 });
      fireEvent.mouseUp(scrim, { button: 0 });
      fireEvent.click(scrim, { button: 0, detail: 1 });

      expect(onClose).not.toHaveBeenCalled();
      expect(nameInput.value).toBe('Security Architecture');

      // Drag starting on scrim and releasing inside dialog
      fireEvent.pointerDown(scrim, { button: 0 });
      fireEvent.mouseDown(scrim, { button: 0 });
      fireEvent.pointerUp(nameInput, { button: 0 });
      fireEvent.mouseUp(nameInput, { button: 0 });
      fireEvent.click(scrim, { button: 0, detail: 1 });

      expect(onClose).not.toHaveBeenCalled();

      // Clean press and release on scrim immediately after rejected drags
      fireEvent.pointerDown(scrim, { button: 0 });
      fireEvent.mouseDown(scrim, { button: 0 });
      fireEvent.pointerUp(scrim, { button: 0 });
      fireEvent.mouseUp(scrim, { button: 0 });
      fireEvent.click(scrim, { button: 0, detail: 1 });

      expect(onClose).toHaveBeenCalledTimes(1);
    });

    it('cycles Tab Input 1 -> ... -> Primary Submit -> Cancel -> Header Close -> IconPicker Tab -> Input 1 skipping (?) triggers (KAN-560, KAN-567)', () => {
      render(
        <MemoryRouter>
          <CreateProjectModal isOpen={true} onClose={vi.fn()} />
        </MemoryRouter>,
      );

      const dialog = screen.getByTestId('create-project-modal');
      expect(document.activeElement?.id).toBe('create-project-name');

      const visited: string[] = [];
      for (let i = 0; i < 9; i += 1) {
        const next = pressTab(dialog);
        const label = next
          ? next.getAttribute('role') === 'tab'
            ? (next.getAttribute('data-testid') ?? 'tab')
            : (next.id || null) ??
              next.getAttribute('data-testid') ??
              next.getAttribute('aria-label') ??
              next.textContent.trim()
          : '';
        visited.push(label);
      }

      expect(visited).toEqual([
        'create-project-identifier',
        'create-project-description',
        'create-project-modules',
        'create-project-skip-loaded-seq',
        'create-project-submit',
        'Cancel',
        'Close create project modal',
        'entity-icon-picker-tab-letters',
        'create-project-name',
      ]);
      expect(document.querySelectorAll('label button.field-help-hint').length).toBe(0);
    });
  });

  describe('EntityIconPicker Integration & Partial Failure Recovery (KAN-567)', () => {
    it('updates live monogram from Project Name/Key and supports Emoji creation', async () => {
      const onClose = vi.fn();
      const onCreated = vi.fn();
      let sentBody: Record<string, unknown> | null = null;

      vi.spyOn(window, 'fetch').mockImplementation((input, init) => {
        const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
        if (url.includes('/api/v1/auth/session')) {
          return Promise.resolve(
            new Response(JSON.stringify({ authenticated: true, csrf_token: 'csrf-proj-emoji' }), {
              status: 200,
              headers: { 'Content-Type': 'application/json' },
            }),
          );
        }
        if (url.includes('/api/v1/projects') && init?.method === 'POST') {
          sentBody = JSON.parse(init.body as string) as Record<string, unknown>;
          return Promise.resolve(
            new Response(
              JSON.stringify({
                id: 'proj-emoji-1',
                identifier: 'KAN',
                name: 'Kanban Core',
                icon_type: 'emoji',
                icon_emoji: '🛡️',
              }),
              { status: 201, headers: { 'Content-Type': 'application/json' } },
            ),
          );
        }
        return Promise.resolve(new Response(null, { status: 404 }));
      });

      render(
        <MemoryRouter>
          <CreateProjectModal isOpen={true} onClose={onClose} onCreated={onCreated} />
        </MemoryRouter>,
      );

      fireEvent.change(screen.getByLabelText('Project Name'), { target: { value: 'Kanban Core' } });
      fireEvent.change(screen.getByLabelText('Project Key', { selector: 'input' }), {
        target: { value: 'KAN' },
      });
      const preview = screen.getByTestId('entity-icon-picker-preview');
      expect(preview.textContent).toBe('KA');

      fireEvent.click(screen.getByTestId('entity-icon-picker-tab-emoji'));
      fireEvent.click(screen.getByTestId('entity-icon-picker-emoji-option-shield'));
      expect(preview.getAttribute('data-icon-mode')).toBe('emoji');

      fireEvent.click(screen.getByTestId('create-project-submit'));

      await waitFor(() => {
        expect(onCreated).toHaveBeenCalledWith(
          expect.objectContaining({ identifier: 'KAN', icon_type: 'emoji', icon_emoji: '🛡️' }),
        );
      });
      expect(sentBody).toEqual(
        expect.objectContaining({
          identifier: 'KAN',
          icon_type: 'emoji',
          icon_emoji: '🛡️',
        }),
      );
      expect(onClose).toHaveBeenCalledTimes(1);
    });

    it('performs atomic two-step Picture creation and recovers from PUT failure without duplicate POST', async () => {
      const onClose = vi.fn();
      const onCreated = vi.fn();
      let postCount = 0;
      let putCount = 0;
      let putShouldFail = true;
      let postIconType: unknown = null;

      vi.spyOn(window, 'fetch').mockImplementation((input, init) => {
        const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
        if (url.includes('/api/v1/auth/session')) {
          return Promise.resolve(
            new Response(JSON.stringify({ authenticated: true, csrf_token: 'csrf-proj-img' }), {
              status: 200,
              headers: { 'Content-Type': 'application/json' },
            }),
          );
        }
        if (url === '/api/v1/projects' && init?.method === 'POST') {
          postCount += 1;
          const parsed = JSON.parse(init.body as string) as Record<string, unknown>;
          postIconType = parsed.icon_type;
          return Promise.resolve(
            new Response(
              JSON.stringify({
                id: 'proj-img-1',
                identifier: 'PIC',
                name: 'Picture Project',
                icon_type: 'letters',
              }),
              { status: 201, headers: { 'Content-Type': 'application/json' } },
            ),
          );
        }
        if (url === '/api/v1/projects/PIC/icon' && init?.method === 'PUT') {
          putCount += 1;
          expect(init.body).toBeInstanceOf(FormData);
          if (putShouldFail) {
            return Promise.resolve(
              new Response(
                JSON.stringify({
                  code: 'PAYLOAD_TOO_LARGE',
                  detail: 'Icon image exceeds maximum 2 MiB limit.',
                }),
                { status: 413, headers: { 'Content-Type': 'application/problem+json' } },
              ),
            );
          }
          return Promise.resolve(
            new Response(
              JSON.stringify({
                id: 'proj-img-1',
                identifier: 'PIC',
                name: 'Picture Project',
                icon_type: 'image',
                icon_url: '/api/v1/projects/PIC/icon?v=xyz789',
              }),
              { status: 200, headers: { 'Content-Type': 'application/json' } },
            ),
          );
        }
        return Promise.resolve(new Response(null, { status: 404 }));
      });

      render(
        <MemoryRouter>
          <CreateProjectModal isOpen={true} onClose={onClose} onCreated={onCreated} />
        </MemoryRouter>,
      );

      fireEvent.change(screen.getByLabelText('Project Name'), { target: { value: 'Picture Project' } });
      fireEvent.change(screen.getByLabelText('Project Key', { selector: 'input' }), {
        target: { value: 'PIC' },
      });

      fireEvent.click(screen.getByTestId('entity-icon-picker-tab-picture'));
      const svgFile = new File(
        ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><circle cx="12" cy="12" r="10"/></svg>'],
        'proj.svg',
        { type: 'image/svg+xml' },
      );
      fireEvent.change(screen.getByTestId('entity-icon-picker-file-input'), {
        target: { files: [svgFile] },
      });

      await waitFor(() => {
        expect(screen.getByTestId('entity-icon-picker-preview').getAttribute('data-icon-mode')).toBe('image');
      });

      fireEvent.click(screen.getByTestId('create-project-submit'));

      const alertBanner = await screen.findByTestId('create-project-icon-error');
      expect(alertBanner.getAttribute('role')).toBe('alert');
      expect(alertBanner.textContent).toContain('Icon image exceeds maximum 2 MiB limit.');
      expect(postCount).toBe(1);
      expect(postIconType).toBe('letters');
      expect(putCount).toBe(1);
      expect(onClose).not.toHaveBeenCalled();

      // Retry via Retry Icon Upload -> ONLY sends PUT, zero duplicate POST
      putShouldFail = false;
      fireEvent.click(screen.getByTestId('create-project-retry-icon-btn'));

      await waitFor(() => {
        expect(onCreated).toHaveBeenCalledWith(
          expect.objectContaining({
            identifier: 'PIC',
            icon_type: 'image',
            icon_url: '/api/v1/projects/PIC/icon?v=xyz789',
          }),
        );
      });
      expect(postCount).toBe(1);
      expect(putCount).toBe(2);
      expect(onClose).toHaveBeenCalledTimes(1);
    });

    it('supports Continue with Letters, Escape after partial failure, and Retry via submit button', async () => {
      const onClose = vi.fn();
      const onCreated = vi.fn();
      let postCount = 0;
      let putCount = 0;

      vi.spyOn(window, 'fetch').mockImplementation((input, init) => {
        const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
        if (url.includes('/api/v1/auth/session')) {
          return Promise.resolve(
            new Response(JSON.stringify({ authenticated: true, csrf_token: 'csrf-proj-cont' }), {
              status: 200,
              headers: { 'Content-Type': 'application/json' },
            }),
          );
        }
        if (url === '/api/v1/projects' && init?.method === 'POST') {
          postCount += 1;
          return Promise.resolve(
            new Response(
              JSON.stringify({
                id: 'proj-cont-1',
                identifier: 'CNT',
                name: 'Continue Project',
                icon_type: 'letters',
              }),
              { status: 201, headers: { 'Content-Type': 'application/json' } },
            ),
          );
        }
        if (url === '/api/v1/projects/CNT/icon' && init?.method === 'PUT') {
          putCount += 1;
          return Promise.resolve(
            new Response(
              JSON.stringify({
                code: 'UNSUPPORTED_MEDIA_TYPE',
                detail: 'Only PNG, JPEG, WebP, and SVG icons are supported.',
              }),
              { status: 415, headers: { 'Content-Type': 'application/problem+json' } },
            ),
          );
        }
        return Promise.resolve(new Response(null, { status: 404 }));
      });

      const { unmount } = render(
        <MemoryRouter>
          <CreateProjectModal isOpen={true} onClose={onClose} onCreated={onCreated} />
        </MemoryRouter>,
      );

      fireEvent.change(screen.getByLabelText('Project Name'), { target: { value: 'Continue Project' } });
      fireEvent.change(screen.getByLabelText('Project Key', { selector: 'input' }), {
        target: { value: 'CNT' },
      });
      fireEvent.click(screen.getByTestId('entity-icon-picker-tab-picture'));
      const svgFile = new File(
        ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><rect width="10" height="10"/></svg>'],
        'proj.svg',
        { type: 'image/svg+xml' },
      );
      fireEvent.change(screen.getByTestId('entity-icon-picker-file-input'), {
        target: { files: [svgFile] },
      });
      await waitFor(() => {
        expect(screen.getByTestId('entity-icon-picker-preview').getAttribute('data-icon-mode')).toBe('image');
      });

      fireEvent.click(screen.getByTestId('create-project-submit'));
      expect(await screen.findByTestId('create-project-icon-error')).toBeDefined();

      // Clicking main submit ("Retry Icon Upload") retries PUT without duplicate POST
      fireEvent.click(screen.getByTestId('create-project-submit'));
      await waitFor(() => {
        expect(putCount).toBe(2);
      });
      expect(postCount).toBe(1);

      // Clicking Continue with Letters finalizes cleanly
      fireEvent.click(screen.getByTestId('create-project-continue-letters-btn'));
      expect(onCreated).toHaveBeenCalledWith(
        expect.objectContaining({ identifier: 'CNT', icon_type: 'letters' }),
      );
      expect(onClose).toHaveBeenCalledTimes(1);
      unmount();

      // Verify Escape after partial failure finalizes cleanly without duplicate POST
      const onClose2 = vi.fn();
      const onCreated2 = vi.fn();
      const { unmount: unmount2 } = render(
        <MemoryRouter>
          <CreateProjectModal isOpen={true} onClose={onClose2} onCreated={onCreated2} />
        </MemoryRouter>,
      );
      fireEvent.change(screen.getByLabelText('Project Name'), { target: { value: 'Escape Partial' } });
      fireEvent.change(screen.getByLabelText('Project Key', { selector: 'input' }), {
        target: { value: 'CNT' },
      });
      fireEvent.click(screen.getByTestId('entity-icon-picker-tab-picture'));
      fireEvent.change(screen.getByTestId('entity-icon-picker-file-input'), {
        target: { files: [svgFile] },
      });
      await waitFor(() => {
        expect(screen.getByTestId('entity-icon-picker-preview').getAttribute('data-icon-mode')).toBe('image');
      });
      fireEvent.click(screen.getByTestId('create-project-submit'));
      expect(await screen.findByTestId('create-project-icon-error')).toBeDefined();
      fireEvent.keyDown(window, { key: 'Escape' });
      expect(onCreated2).toHaveBeenCalledWith(expect.objectContaining({ identifier: 'CNT' }));
      expect(onClose2).toHaveBeenCalledTimes(1);
      unmount2();

      // Also verify Cancel button after partial failure calls handleClose branch
      const onClose3 = vi.fn();
      const onCreated3 = vi.fn();
      render(
        <MemoryRouter>
          <CreateProjectModal isOpen={true} onClose={onClose3} onCreated={onCreated3} />
        </MemoryRouter>,
      );
      fireEvent.change(screen.getByLabelText('Project Name'), { target: { value: 'Cancel Partial' } });
      fireEvent.change(screen.getByLabelText('Project Key', { selector: 'input' }), {
        target: { value: 'CNT' },
      });
      fireEvent.click(screen.getByTestId('entity-icon-picker-tab-picture'));
      fireEvent.change(screen.getByTestId('entity-icon-picker-file-input'), {
        target: { files: [svgFile] },
      });
      await waitFor(() => {
        expect(screen.getByTestId('entity-icon-picker-preview').getAttribute('data-icon-mode')).toBe('image');
      });
      fireEvent.click(screen.getByTestId('create-project-submit'));
      expect(await screen.findByTestId('create-project-icon-error')).toBeDefined();
      fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
      expect(onCreated3).toHaveBeenCalledWith(expect.objectContaining({ identifier: 'CNT' }));
      expect(onClose3).toHaveBeenCalledTimes(1);
    });

    it('clears iconUploadError when switching back to Letters after partial failure and covers Error/fallback catch branches', async () => {
      const onClose = vi.fn();
      const onCreated = vi.fn();
      let postCount = 0;
      let putMode: 'error' | 'string' = 'error';

      vi.spyOn(window, 'fetch').mockImplementation((input, init) => {
        const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
        if (url.includes('/api/v1/auth/session')) {
          return Promise.resolve(
            new Response(JSON.stringify({ authenticated: true, csrf_token: 'csrf-proj-err' }), {
              status: 200,
              headers: { 'Content-Type': 'application/json' },
            }),
          );
        }
        if (url === '/api/v1/projects' && init?.method === 'POST') {
          postCount += 1;
          return Promise.resolve(
            new Response(
              JSON.stringify({ id: 'proj-err-1', identifier: 'ERR', name: 'Err Proj', icon_type: 'letters' }),
              { status: 201, headers: { 'Content-Type': 'application/json' } },
            ),
          );
        }
        if (url === '/api/v1/projects/ERR/icon' && init?.method === 'PUT') {
          if (putMode === 'error') {
            return Promise.reject(new Error('Project icon socket drop'));
          }
          // eslint-disable-next-line @typescript-eslint/prefer-promise-reject-errors
          return Promise.reject('raw string proj upload error');
        }
        return Promise.resolve(new Response(null, { status: 404 }));
      });

      render(
        <MemoryRouter>
          <CreateProjectModal isOpen={true} onClose={onClose} onCreated={onCreated} />
        </MemoryRouter>,
      );

      fireEvent.change(screen.getByLabelText('Project Name'), { target: { value: 'Err Proj' } });
      fireEvent.change(screen.getByLabelText('Project Key', { selector: 'input' }), {
        target: { value: 'ERR' },
      });
      fireEvent.click(screen.getByTestId('entity-icon-picker-tab-picture'));
      const svgFile = new File(
        ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><rect width="10" height="10"/></svg>'],
        'proj.svg',
        { type: 'image/svg+xml' },
      );
      fireEvent.change(screen.getByTestId('entity-icon-picker-file-input'), {
        target: { files: [svgFile] },
      });
      await waitFor(() => {
        expect(screen.getByTestId('entity-icon-picker-preview').getAttribute('data-icon-mode')).toBe('image');
      });

      fireEvent.click(screen.getByTestId('create-project-submit'));
      expect(await screen.findByTestId('create-project-icon-error')).toBeDefined();
      expect(screen.getByTestId('create-project-icon-error').textContent).toContain('Project icon socket drop');

      putMode = 'string';
      fireEvent.click(screen.getByTestId('create-project-retry-icon-btn'));
      await waitFor(() => {
        expect(screen.getByTestId('create-project-icon-error').textContent).toContain(
          'Failed to upload project icon.',
        );
      });

      // Switch back to Letters -> clears iconUploadError, and submitting finalizes without duplicate POST
      fireEvent.click(screen.getByTestId('entity-icon-picker-tab-letters'));
      expect(screen.queryByTestId('create-project-icon-error')).toBeNull();
      fireEvent.click(screen.getByTestId('create-project-submit'));
      expect(onCreated).toHaveBeenCalledWith(expect.objectContaining({ identifier: 'ERR' }));
      expect(postCount).toBe(1);
    });
  });
});
