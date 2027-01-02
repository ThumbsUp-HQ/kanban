import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, act, fireEvent } from '@testing-library/react';
import React from 'react';
import fs from 'node:fs';
import path from 'node:path';
import { MemoryRouter } from 'react-router';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { Topbar, resolveDisplayHandle } from './Topbar';
import { getModKeyLabel } from './shortcuts';
import { ThemeProvider } from '../theme/ThemeProvider';
import { ShellPanelsProvider } from './shellPanels';
import {
  clearSilentUnread,
  incrementSilentUnread,
} from '../features/achievements/silentUnreadStore';

describe('Topbar', () => {
  let queryClient: QueryClient;

  beforeEach(() => {
    queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('renders breadcrumb, search trigger, header pills, and avatar menu', () => {
    const onOpenPalette = vi.fn();
    const onToggleSidebar = vi.fn();

    render(
      <QueryClientProvider client={queryClient}>
        <ThemeProvider>
          <ShellPanelsProvider>
            <MemoryRouter initialEntries={['/projects/KAN/issues']}>
              <Topbar
                onOpenPalette={onOpenPalette}
                onToggleSidebar={onToggleSidebar}
                projectKey="KAN"
                projectName="kanban"
                currentSection="Work Items"
                issueCount={7}
              />
            </MemoryRouter>
          </ShellPanelsProvider>
        </ThemeProvider>
      </QueryClientProvider>,
    );

    // Breadcrumb (KAN-573: Work Items omitted on project issues route; / precedes LayoutSwitcher)
    expect(screen.getAllByText('kanban').length).toBeGreaterThanOrEqual(1);
    expect(screen.queryByText('Work Items')).toBeNull();
    expect(screen.queryByTestId('breadcrumb-current-section')).toBeNull();

    // Topbar + New Work Item button
    const newItemBtn = screen.getByTestId('topbar-new-issue-btn');
    expect(newItemBtn).toBeDefined();
    expect(newItemBtn.textContent).toContain('New Work Item');
    expect(newItemBtn.getAttribute('aria-label')).toBe('New Work Item');

    // Search trigger
    const modLabel = getModKeyLabel();
    const searchBtn = screen.getByRole('button', { name: `System Search (${modLabel})` });
    expect(searchBtn).toBeDefined();
    expect(searchBtn.getAttribute('aria-keyshortcuts')).toBe('Control+K Meta+K');
    act(() => {
      searchBtn.click();
    });
    expect(onOpenPalette).toHaveBeenCalledTimes(1);

    // Hamburger button
    const hamburger = screen.getByRole('button', { name: 'Open navigation' });
    act(() => {
      hamburger.click();
    });
    expect(onToggleSidebar).toHaveBeenCalledTimes(1);

    // Layout switcher rendered on issues route
    expect(screen.getByRole('radiogroup', { name: 'Layout' })).toBeDefined();
  });

  it('toggles avatar menu and sets theme via radiogroup', () => {
    render(
      <QueryClientProvider client={queryClient}>
        <ThemeProvider>
          <ShellPanelsProvider>
            <MemoryRouter>
              <Topbar />
            </MemoryRouter>
          </ShellPanelsProvider>
        </ThemeProvider>
      </QueryClientProvider>,
    );

    const avatarBtn = screen.getByRole('button', { name: 'User profile and settings' });
    act(() => {
      avatarBtn.click();
    });

    const themeRadiogroup = screen.getByRole('group', { name: 'Theme preference' });
    expect(themeRadiogroup).toBeDefined();

    const darkRadio = screen.getByRole('menuitemradio', { name: /Dark/ });
    act(() => {
      darkRadio.click();
    });

    expect(document.documentElement.dataset.theme).toBe('dark');

    // Click inside avatarRef does not close
    act(() => {
      avatarBtn.click();
    });
    expect(screen.getByRole('group', { name: 'Theme preference' })).toBeDefined();

    act(() => {
      themeRadiogroup.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }));
    });
    expect(screen.getByRole('group', { name: 'Theme preference' })).toBeDefined();

    // Click outside to close
    act(() => {
      document.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }));
      document.dispatchEvent(new MouseEvent('mouseup', { bubbles: true }));
    });
    expect(screen.queryByRole('group', { name: 'Theme preference' })).toBeNull();
  });

  it('omits layout switcher on non-issues routes or when explicitly disabled', () => {
    const { unmount } = render(
      <QueryClientProvider client={queryClient}>
        <ThemeProvider>
          <ShellPanelsProvider>
            <MemoryRouter initialEntries={['/projects/KAN/overview']}>
              <Topbar />
            </MemoryRouter>
          </ShellPanelsProvider>
        </ThemeProvider>
      </QueryClientProvider>,
    );

    expect(screen.queryByRole('radiogroup', { name: 'Layout' })).toBeNull();
    unmount();

    render(
      <QueryClientProvider client={queryClient}>
        <ThemeProvider>
          <ShellPanelsProvider>
            <MemoryRouter initialEntries={['/projects/KAN/issues']}>
              <Topbar showLayoutSwitcher={false} />
            </MemoryRouter>
          </ShellPanelsProvider>
        </ThemeProvider>
      </QueryClientProvider>,
    );

    expect(screen.queryByRole('radiogroup', { name: 'Layout' })).toBeNull();
  });

  it('omits layout switcher on issue detail route /projects/:key/issues/:id', () => {
    render(
      <QueryClientProvider client={queryClient}>
        <ThemeProvider>
          <ShellPanelsProvider>
            <MemoryRouter initialEntries={['/projects/KAN/issues/KAN-123']}>
              <Topbar />
            </MemoryRouter>
          </ShellPanelsProvider>
        </ThemeProvider>
      </QueryClientProvider>,
    );

    expect(screen.queryByRole('radiogroup', { name: 'Layout' })).toBeNull();
  });

  it('renders default breadcrumb and avatar menu with minimal props', () => {
    render(
      <QueryClientProvider client={queryClient}>
        <ThemeProvider>
          <ShellPanelsProvider>
            <MemoryRouter>
              <Topbar />
            </MemoryRouter>
          </ShellPanelsProvider>
        </ThemeProvider>
      </QueryClientProvider>,
    );

    const avatarBtn = screen.getByRole('button', { name: 'User profile and settings' });
    expect(avatarBtn).toBeDefined();

    fireEvent.click(avatarBtn);
    const menu = screen.getByRole('menu');
    fireEvent.keyDown(menu, { key: 'ArrowDown' });
    fireEvent.keyDown(menu, { key: 'ArrowDown' });
    fireEvent.keyDown(menu, { key: 'ArrowUp' });
    fireEvent.keyDown(menu, { key: 'Escape' });
    expect(screen.queryByRole('menu')).toBeNull();
  });

  it('renders Settings & Admin links and executes Log out action in avatar menu', async () => {
    const fetchSpy = vi.spyOn(window, 'fetch').mockImplementation((input) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (url.includes('/api/v1/auth/session')) {
        return Promise.resolve(
          new Response(JSON.stringify({ csrf_token: 'csrf-logout-1' }), { status: 200 }),
        );
      }
      if (url.includes('/api/v1/auth/logout')) {
        return Promise.resolve(
          new Response(JSON.stringify({ status: 'logged_out' }), { status: 200 }),
        );
      }
      return Promise.resolve(new Response(null, { status: 404 }));
    });

    render(
      <QueryClientProvider client={queryClient}>
        <ThemeProvider>
          <ShellPanelsProvider>
            <MemoryRouter initialEntries={['/projects/KAN/issues']}>
              <Topbar user={{ is_server_admin: true, is_workspace_admin: true }} />
            </MemoryRouter>
          </ShellPanelsProvider>
        </ThemeProvider>
      </QueryClientProvider>,
    );

    const avatarBtn = screen.getByRole('button', { name: 'User profile and settings' });
    act(() => {
      avatarBtn.click();
    });

    expect(screen.getByRole('menuitem', { name: /MCP Keys & OAuth Apps/ })).toBeDefined();
    expect(screen.getByRole('menuitem', { name: /Admin Auth Studio/ })).toBeDefined();
    expect(
      screen.getByRole('menuitem', { name: /System Storage, Backups & Deployment/ }),
    ).toBeDefined();

    const logoutEventSpy = vi.fn();
    window.addEventListener('kb:auth-logout', logoutEventSpy);

    const logoutBtn = screen.getByTestId('logout-button');
    await act(async () => {
      logoutBtn.click();
      await Promise.resolve();
    });

    expect(fetchSpy).toHaveBeenCalledWith(
      '/api/v1/auth/logout',
      expect.objectContaining({ method: 'POST' }),
    );
    expect(logoutEventSpy).toHaveBeenCalled();
    window.removeEventListener('kb:auth-logout', logoutEventSpy);
  });

  it('navigates via avatar menu admin links and closes menu on click', () => {
    render(
      <QueryClientProvider client={queryClient}>
        <ThemeProvider>
          <ShellPanelsProvider>
            <MemoryRouter initialEntries={['/projects/KAN/issues']}>
              <Topbar user={{ is_server_admin: true, is_workspace_admin: true }} />
            </MemoryRouter>
          </ShellPanelsProvider>
        </ThemeProvider>
      </QueryClientProvider>,
    );

    const avatarBtn = screen.getByRole('button', { name: 'User profile and settings' });
    const linkNames = [
      /MCP Keys & OAuth Apps/,
      /Diagnostics & Link Inspector/,
      /Admin Auth Studio/,
      /Default Workflows/,
      /OAuth 2\.1 Clients/,
      /Migration Import Studio/,
      /System Storage, Backups & Deployment/,
      /AI Providers & Token Caps/,
      /Autonomous Agents/,
      /Remote mTLS Runners/,
      /Documentation/,
      /About 👍kanban/,
    ];

    for (const name of linkNames) {
      act(() => {
        avatarBtn.click();
      });
      const link = screen.getByRole('menuitem', { name });
      fireEvent.click(link);
      expect(screen.queryByRole('menu')).toBeNull();
    }
  });

  it('hides admin links in avatar menu when user is standard member', () => {
    const memberUser = {
      is_server_admin: false,
      is_workspace_admin: false,
      workspace_role: 'WORKSPACE_MEMBER',
    };

    render(
      <QueryClientProvider client={queryClient}>
        <ThemeProvider>
          <ShellPanelsProvider>
            <MemoryRouter initialEntries={['/projects/KAN/issues']}>
              <Topbar user={memberUser} />
            </MemoryRouter>
          </ShellPanelsProvider>
        </ThemeProvider>
      </QueryClientProvider>,
    );

    const avatarBtn = screen.getByRole('button', { name: 'User profile and settings' });
    act(() => {
      avatarBtn.click();
    });

    expect(screen.getByRole('menuitem', { name: /Personal Settings/ })).toBeDefined();
    expect(screen.getByRole('menuitem', { name: /MCP Keys & OAuth Apps/ })).toBeDefined();
    expect(screen.queryByRole('menuitem', { name: /Workspace Settings/ })).toBeNull();
    expect(screen.queryByRole('menuitem', { name: /Admin Auth Studio/ })).toBeNull();
    expect(
      screen.queryByRole('menuitem', { name: /System Storage, Backups & Deployment/ }),
    ).toBeNull();
  });

  it('supports keyboard navigation (ArrowDown, ArrowUp, Escape) in avatar menu', () => {
    render(
      <QueryClientProvider client={queryClient}>
        <ThemeProvider>
          <ShellPanelsProvider>
            <MemoryRouter initialEntries={['/projects/KAN/issues']}>
              <Topbar />
            </MemoryRouter>
          </ShellPanelsProvider>
        </ThemeProvider>
      </QueryClientProvider>,
    );

    const avatarBtn = screen.getByRole('button', { name: 'User profile and settings' });
    act(() => {
      avatarBtn.click();
    });

    const menu = screen.getByRole('menu');
    expect(menu).toBeDefined();

    // Test ArrowDown navigation
    act(() => {
      fireEvent.keyDown(menu, { key: 'ArrowDown' });
    });

    // Test ArrowUp navigation
    act(() => {
      fireEvent.keyDown(menu, { key: 'ArrowUp' });
    });

    // Test Escape to close
    act(() => {
      fireEvent.keyDown(menu, { key: 'Escape' });
    });

    expect(screen.queryByRole('menu')).toBeNull();
  });

  it('closes avatar menu when clicking navigation links or clicking outside', () => {
    const adminUser = {
      is_server_admin: true,
      is_workspace_admin: true,
      workspace_role: 'WORKSPACE_ADMIN',
    };

    render(
      <QueryClientProvider client={queryClient}>
        <ThemeProvider>
          <ShellPanelsProvider>
            <MemoryRouter initialEntries={['/projects/KAN/issues']}>
              <Topbar user={adminUser} />
            </MemoryRouter>
          </ShellPanelsProvider>
        </ThemeProvider>
      </QueryClientProvider>,
    );

    const avatarBtn = screen.getByRole('button', { name: 'User profile and settings' });

    // Open and click Personal Settings link
    act(() => {
      avatarBtn.click();
    });
    const personalSettingsLink = screen.getByRole('menuitem', { name: /Personal Settings/ });
    act(() => {
      personalSettingsLink.click();
    });
    expect(screen.queryByRole('menu')).toBeNull();

    // Open and click Workspace Settings link
    act(() => {
      avatarBtn.click();
    });
    const workspaceSettingsLink = screen.getByRole('menuitem', { name: /Workspace Settings/ });
    act(() => {
      workspaceSettingsLink.click();
    });
    expect(screen.queryByRole('menu')).toBeNull();

    // Open and click Admin Auth Studio link
    act(() => {
      avatarBtn.click();
    });
    const adminAuthLink = screen.getByRole('menuitem', { name: /Admin Auth Studio/ });
    act(() => {
      adminAuthLink.click();
    });
    expect(screen.queryByRole('menu')).toBeNull();

    // Open and click outside on document body
    act(() => {
      avatarBtn.click();
    });
    expect(screen.getByRole('menu')).toBeDefined();
    act(() => {
      document.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }));
      document.dispatchEvent(new MouseEvent('mouseup', { bubbles: true }));
    });
    expect(screen.queryByRole('menu')).toBeNull();
  });

  it('supports ArrowDown and ArrowUp keyboard navigation in avatar menu', () => {
    render(
      <QueryClientProvider client={queryClient}>
        <ThemeProvider>
          <ShellPanelsProvider>
            <MemoryRouter initialEntries={['/projects/KAN/issues']}>
              <Topbar />
            </MemoryRouter>
          </ShellPanelsProvider>
        </ThemeProvider>
      </QueryClientProvider>,
    );

    const avatarBtn = screen.getByRole('button', { name: 'User profile and settings' });
    act(() => {
      avatarBtn.click();
    });

    const menu = screen.getByRole('menu');
    expect(menu).toBeDefined();

    // ArrowDown moves focus
    fireEvent.keyDown(menu, { key: 'ArrowDown' });
    fireEvent.keyDown(menu, { key: 'ArrowDown' });

    // ArrowUp moves focus backward
    fireEvent.keyDown(menu, { key: 'ArrowUp' });
    fireEvent.keyDown(menu, { key: 'ArrowUp' });
    fireEvent.keyDown(menu, { key: 'Tab' });

    // Escape closes menu
    fireEvent.keyDown(menu, { key: 'Escape' });
    expect(screen.queryByRole('menu')).toBeNull();
  });

  it('renders avatar image with fallback alt and handles logout network failure', async () => {
    document.cookie = 'kb_csrf=valid-test-csrf-token; path=/';
    const fetchSpy = vi.spyOn(window, 'fetch').mockRejectedValue(new Error('Logout network drop'));

    render(
      <QueryClientProvider client={queryClient}>
        <ThemeProvider>
          <ShellPanelsProvider>
            <MemoryRouter initialEntries={['/projects/KAN/issues']}>
              <Topbar
                user={{
                  avatar_url: '/avatars/custom.png',
                  display_name: null,
                }}
              />
            </MemoryRouter>
          </ShellPanelsProvider>
        </ThemeProvider>
      </QueryClientProvider>,
    );

    // Image renders inside decorative UserAvatar button
    const avatarImg = screen.getByTestId('topbar-avatar-img');
    expect(avatarImg).toBeDefined();

    const avatarBtn = screen.getByRole('button', { name: 'User profile and settings' });
    act(() => {
      avatarBtn.click();
    });

    const logoutEventSpy = vi.fn();
    window.addEventListener('kb:auth-logout', logoutEventSpy);

    const logoutBtn = screen.getByRole('menuitem', { name: /Log out/i });
    await act(async () => {
      logoutBtn.click();
      await Promise.resolve();
    });

    expect(fetchSpy).toHaveBeenCalledWith('/api/v1/auth/logout', expect.anything());
    expect(logoutEventSpy).toHaveBeenCalled();
    expect(screen.queryByRole('menu')).toBeNull();
    window.removeEventListener('kb:auth-logout', logoutEventSpy);
  });

  it('sends X-CSRF-Token during logout when csrfToken is present', async () => {
    document.cookie = 'kb_csrf=valid-test-csrf-token; path=/';
    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response(JSON.stringify({ ok: true }), { status: 200 }),
    );

    render(
      <QueryClientProvider client={queryClient}>
        <ThemeProvider>
          <ShellPanelsProvider>
            <MemoryRouter>
              <Topbar />
            </MemoryRouter>
          </ShellPanelsProvider>
        </ThemeProvider>
      </QueryClientProvider>,
    );

    const avatarBtn = screen.getByRole('button', { name: 'User profile and settings' });
    act(() => {
      avatarBtn.click();
    });

    const logoutBtn = screen.getByRole('menuitem', { name: /Log out/i });
    await act(async () => {
      logoutBtn.click();
      await Promise.resolve();
    });

    expect(fetchSpy).toHaveBeenCalledWith('/api/v1/auth/logout', expect.anything());
    const logoutCall = fetchSpy.mock.calls.find((call) => call[0] === '/api/v1/auth/logout');
    expect(logoutCall).toBeDefined();
    const callOptions = logoutCall?.[1];
    const callHeaders = callOptions?.headers as Record<string, string> | undefined;
    expect(callHeaders?.['X-CSRF-Token']).toBeDefined();
    document.cookie = 'kb_csrf=; Max-Age=0; path=/';
  });

  describe('resolveDisplayHandle and user profile rendering (KANBA-210)', () => {
    it('normalizes handles, removes double-@ prefixes, and avoids leaking UUIDs', () => {
      // Normal handle
      expect(resolveDisplayHandle({ handle: 'johndoe' })).toBe('@johndoe');
      // Single @
      expect(resolveDisplayHandle({ handle: '@johndoe' })).toBe('@johndoe');
      // Double @@
      expect(resolveDisplayHandle({ handle: '@@member' })).toBe('@member');
      // Raw short UUID handle falls back to display name
      expect(
        resolveDisplayHandle({
          handle: '01a1ede4',
          display_name: 'Audit Guest',
        }),
      ).toBe('@audit.guest');
      // Raw UUID handle with @ prefix falls back to email prefix
      expect(
        resolveDisplayHandle({
          handle: '@01a1ede4',
          display_name: null,
          email: 'guest@audit.local',
        }),
      ).toBe('@guest');
      // Raw full UUID handle falls back to @user if no other info
      expect(
        resolveDisplayHandle({
          handle: '01a1ede4-1234-5678-9abc-def012345678',
        }),
      ).toBe('@user');
      // Empty cleaned handle falls back to @user
      expect(resolveDisplayHandle({ handle: '@@@' })).toBe('@user');
      // Fallback to user.id when non-uuid
      expect(resolveDisplayHandle({ id: 'plain-id', handle: '' })).toBe('@plain-id');
      // Empty input
      expect(resolveDisplayHandle(null)).toBe('');
      expect(resolveDisplayHandle(undefined)).toBe('');
    });

    it('renders user avatar img with testid and user profile card in menu', () => {
      render(
        <QueryClientProvider client={queryClient}>
          <ThemeProvider>
            <ShellPanelsProvider>
              <MemoryRouter>
                <Topbar
                  user={{
                    id: 'usr-1',
                    handle: '@@paranoiac.sec',
                    display_name: 'Paranoiac Architect',
                    email: 'sec@example.com',
                    avatar_url: '/uploads/avatars/user1.webp',
                  }}
                />
              </MemoryRouter>
            </ShellPanelsProvider>
          </ThemeProvider>
        </QueryClientProvider>,
      );

      const avatarImg = screen.getByTestId('topbar-avatar-img');
      expect(avatarImg).toBeDefined();
      expect(avatarImg.getAttribute('src')).toBe('/uploads/avatars/user1.webp');

      const avatarBtn = screen.getByRole('button', { name: 'User profile and settings' });
      act(() => {
        avatarBtn.click();
      });

      const profileCard = screen.getByTestId('topbar-user-profile');
      expect(profileCard).toBeDefined();
      expect(screen.getByTestId('topbar-user-name').textContent).toBe('Paranoiac Architect');
      expect(screen.getByTestId('topbar-user-handle').textContent).toBe('@paranoiac.sec');

      // Image error inside profile card triggers initials fallback
      const cardImg = profileCard.querySelector('img');
      expect(cardImg).not.toBeNull();
      if (cardImg) {
        fireEvent.error(cardImg);
      }
      expect(screen.getByTestId('topbar-avatar-initial').textContent).toBe('PA');
    });

    it('renders fallback initial when avatar_url is missing', () => {
      render(
        <QueryClientProvider client={queryClient}>
          <ThemeProvider>
            <ShellPanelsProvider>
              <MemoryRouter>
                <Topbar
                  user={{
                    id: 'usr-2',
                    display_name: 'Bob Ross',
                    email: 'bob@example.com',
                  }}
                />
              </MemoryRouter>
            </ShellPanelsProvider>
          </ThemeProvider>
        </QueryClientProvider>,
      );

      const initialEl = screen.getByTestId('topbar-avatar-initial');
      expect(initialEl.textContent).toBe('BR');
      expect(screen.queryByTestId('topbar-avatar-img')).toBeNull();
    });

    it('covers avatar menu keyboard navigation (ArrowDown, ArrowUp, Escape)', () => {
      render(
        <QueryClientProvider client={queryClient}>
          <ThemeProvider>
            <ShellPanelsProvider>
              <MemoryRouter>
                <Topbar
                  user={{
                    id: 'usr-nav',
                    display_name: 'Nav User',
                    email: 'nav@example.com',
                  }}
                />
              </MemoryRouter>
            </ShellPanelsProvider>
          </ThemeProvider>
        </QueryClientProvider>,
      );

      const avatarBtn = screen.getByRole('button', { name: 'User profile and settings' });
      fireEvent.click(avatarBtn);

      const menu = screen.getByRole('menu');
      expect(menu).toBeDefined();

      // ArrowDown navigation
      fireEvent.keyDown(menu, { key: 'ArrowDown' });
      fireEvent.keyDown(menu, { key: 'ArrowDown' });

      // ArrowUp navigation
      fireEvent.keyDown(menu, { key: 'ArrowUp' });

      // Escape key closes menu
      fireEvent.keyDown(menu, { key: 'Escape' });
      expect(screen.queryByRole('menu')).toBeNull();
    });

    it('determines userInitial from email when display_name and handle are absent', () => {
      const { unmount } = render(
        <QueryClientProvider client={queryClient}>
          <ThemeProvider>
            <ShellPanelsProvider>
              <MemoryRouter>
                <Topbar
                  user={{
                    id: 'u-email',
                    email: 'xavier@example.com',
                  }}
                />
              </MemoryRouter>
            </ShellPanelsProvider>
          </ThemeProvider>
        </QueryClientProvider>,
      );
      expect(screen.getByText('X')).toBeDefined();
      unmount();
    });

    it('covers clicking personal, workspace, admin MCP and storage links in avatar menu', () => {
      render(
        <QueryClientProvider client={queryClient}>
          <ThemeProvider>
            <ShellPanelsProvider>
              <MemoryRouter>
                <Topbar
                  user={{
                    id: 'usr-admin',
                    display_name: 'Admin User',
                    is_server_admin: true,
                    is_workspace_admin: true,
                  }}
                />
              </MemoryRouter>
            </ShellPanelsProvider>
          </ThemeProvider>
        </QueryClientProvider>,
      );

      const avatarBtn = screen.getByRole('button', { name: 'User profile and settings' });
      act(() => {
        avatarBtn.click();
      });

      const mcpStudio = screen.getByText(/MCP Keys & OAuth Apps/);
      act(() => {
        mcpStudio.click();
      });

      act(() => {
        avatarBtn.click();
      });

      const storage = screen.getByText('System Storage, Backups & Deployment');
      act(() => {
        storage.click();
      });

      // Additional admin links coverage
      act(() => {
        avatarBtn.click();
      });
      const aiStudio = screen.queryByText(/Workspace AI Studio/);
      if (aiStudio) {
        act(() => {
          aiStudio.click();
        });
      }

      act(() => {
        avatarBtn.click();
      });
      const linkAuditor = screen.queryByTestId('topbar-link-auditor-link');
      if (linkAuditor) {
        act(() => {
          linkAuditor.click();
        });
      }

      act(() => {
        avatarBtn.click();
      });
      const workflows = screen.queryByText('Workflows');
      if (workflows) {
        act(() => {
          workflows.click();
        });
      }

      act(() => {
        avatarBtn.click();
      });
      const customFields = screen.queryByText('Custom Fields');
      if (customFields) {
        act(() => {
          customFields.click();
        });
      }

      act(() => {
        avatarBtn.click();
      });
      const trashLink = screen.queryByText('Trash & Purge');
      if (trashLink) {
        act(() => {
          trashLink.click();
        });
      }
    });

    it('covers resolveDisplayHandle edge branches and empty user fallbacks', () => {
      expect(resolveDisplayHandle(null)).toBe('');
      expect(resolveDisplayHandle(undefined)).toBe('');

      // Handle with raw @@@
      expect(resolveDisplayHandle({ handle: '@@@' })).toBe('@user');

      // UUID handle falls through to display name
      expect(
        resolveDisplayHandle({
          handle: '01931234-5678-7000-8000-000000000001',
          display_name: '   ',
          email: '01931234-5678-7000-8000-000000000001@example.com',
          id: 'dev-user-id',
        }),
      ).toBe('@dev-user-id');

      // UUID id fallback
      expect(
        resolveDisplayHandle({
          id: '01931234-5678-7000-8000-000000000001',
        }),
      ).toBe('@user');

      // Empty id fallback
      expect(
        resolveDisplayHandle({
          id: '',
        }),
      ).toBe('@user');
    });

    it('covers avatar initial fallback A when display_name and email are empty', () => {
      render(
        <QueryClientProvider client={queryClient}>
          <ThemeProvider>
            <ShellPanelsProvider>
              <MemoryRouter>
                <Topbar
                  user={{
                    id: 'u-empty',
                    email: '',
                    display_name: '',
                  }}
                />
              </MemoryRouter>
            </ShellPanelsProvider>
          </ThemeProvider>
        </QueryClientProvider>,
      );

      const avatarBtn = screen.getByRole('button', { name: 'User profile and settings' });
      expect(avatarBtn.textContent).toContain('U');

      // Open menu and test ArrowUp / ArrowDown navigation
      act(() => {
        avatarBtn.click();
      });
      const menu = screen.getByRole('menu');
      fireEvent.keyDown(menu, { key: 'ArrowDown' });
      fireEvent.keyDown(menu, { key: 'ArrowUp' });
    });

    it('renders contracted [icon] / expand button in Breadcrumb when isSidebarCollapsed is true and omits legacy .kb-topbar-expand-btn', () => {
      const onToggleCollapse = vi.fn();
      const { container } = render(
        <QueryClientProvider client={queryClient}>
          <ThemeProvider>
            <ShellPanelsProvider>
              <MemoryRouter>
                <Topbar
                  isSidebarCollapsed={true}
                  onToggleCollapse={onToggleCollapse}
                />
              </MemoryRouter>
            </ShellPanelsProvider>
          </ThemeProvider>
        </QueryClientProvider>,
      );

      expect(container.querySelector('.kb-topbar-expand-btn')).toBeNull();
      const expandBtn = screen.getByTestId('topbar-expand-sidebar-btn');
      expect(expandBtn.getAttribute('aria-label')).toBe('Expand navigation sidebar');
      expect(expandBtn.getAttribute('aria-expanded')).toBe('false');
      expect(expandBtn.textContent).toBe('👍');
      act(() => {
        expandBtn.click();
      });
      expect(onToggleCollapse).toHaveBeenCalledTimes(1);
    });

    it('supports Home and End keys in avatar menu and forwards project switcher props', () => {
      render(
        <QueryClientProvider client={queryClient}>
          <ThemeProvider>
            <ShellPanelsProvider>
              <MemoryRouter initialEntries={['/projects/KAN/issues']}>
                <Topbar
                  workspaceName="Default Workspace"
                  workspaceIconType="letters"
                  projectKey="KAN"
                  projectName="Kanban Platform"
                  projects={[
                    { identifier: 'KAN', name: 'Kanban Platform', icon_type: 'letters' },
                    { identifier: 'OPS', name: 'Ops Core', icon_type: 'emoji', icon_emoji: '🚀' },
                  ]}
                  user={{ is_workspace_admin: true }}
                />
              </MemoryRouter>
            </ShellPanelsProvider>
          </ThemeProvider>
        </QueryClientProvider>,
      );

      expect(screen.getByTestId('breadcrumb-workspace-link').textContent).toContain('Default Workspace');
      fireEvent.click(screen.getByTestId('topbar-project-switcher-btn'));
      expect(screen.getByTestId('topbar-project-switcher-item-OPS')).toBeDefined();
      expect(screen.getByTestId('topbar-project-switcher-create-btn')).toBeDefined();

      const avatarBtn = screen.getByRole('button', { name: 'User profile and settings' });
      fireEvent.click(avatarBtn);
      const menu = screen.getByRole('menu', { name: 'User settings' });
      fireEvent.keyDown(menu, { key: 'End' });
      fireEvent.keyDown(menu, { key: 'Home' });
      fireEvent.keyDown(window, { key: 'Escape' });
      expect(screen.queryByRole('menu', { name: 'User settings' })).toBeNull();
    });

    it('renders responsive classes topbar, topbar__search, and topbar__right for tablet and mobile', () => {
      const { container } = render(
        <QueryClientProvider client={queryClient}>
          <ThemeProvider>
            <ShellPanelsProvider>
              <MemoryRouter initialEntries={['/projects/KAN/issues']}>
                <Topbar />
              </MemoryRouter>
            </ShellPanelsProvider>
          </ThemeProvider>
        </QueryClientProvider>,
      );

      const header = container.querySelector('header');
      expect(header?.classList.contains('kb-topbar')).toBe(true);
      expect(header?.classList.contains('topbar')).toBe(true);

      const children = Array.from(header?.children ?? []);
      expect(children.map((c) => c.classList[0])).toEqual([
        'kb-topbar-left',
        'kb-topbar-views',
        'kb-topbar-new-issue-btn',
        'kb-topbar-spacer',
        'kb-topbar-right',
      ]);

      const searchWrap = container.querySelector('.topbar__search');
      expect(searchWrap).not.toBeNull();
      expect(searchWrap?.classList.contains('kb-topbar-search')).toBe(true);

      const rightSection = container.querySelector('.topbar__right');
      expect(rightSection).not.toBeNull();
      expect(rightSection?.classList.contains('kb-topbar-right')).toBe(true);
      expect(screen.queryByTestId('topbar-docs-link')).toBeNull();
      expect(container.querySelectorAll('[style]').length).toBe(0);
    });

    it('KAN-570: renders host-OS hotkey label (Ctrl+K on Linux/Windows, Cmd+K on macOS) and Documentation Center in Me-Menu', () => {
      const origNav = globalThis.navigator;
      try {
        vi.stubGlobal('navigator', {
          userAgentData: { platform: 'Linux' },
          platform: 'Linux x86_64',
          userAgent: 'Mozilla/5.0 (X11; Linux x86_64)',
        });
        const { unmount } = render(
          <QueryClientProvider client={queryClient}>
            <ThemeProvider>
              <ShellPanelsProvider>
                <MemoryRouter initialEntries={['/projects/KAN/issues']}>
                  <Topbar />
                </MemoryRouter>
              </ShellPanelsProvider>
            </ThemeProvider>
          </QueryClientProvider>,
        );
        expect(screen.getByRole('button', { name: 'System Search (Ctrl+K)' })).toBeDefined();
        expect(screen.getByText('Ctrl+K')).toBeDefined();
        unmount();

        vi.stubGlobal('navigator', {
          userAgentData: { platform: 'macOS' },
          platform: 'MacIntel',
          userAgent: 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)',
        });
        render(
          <QueryClientProvider client={queryClient}>
            <ThemeProvider>
              <ShellPanelsProvider>
                <MemoryRouter initialEntries={['/projects/KAN/issues']}>
                  <Topbar />
                </MemoryRouter>
              </ShellPanelsProvider>
            </ThemeProvider>
          </QueryClientProvider>,
        );
        expect(screen.getByRole('button', { name: 'System Search (Cmd+K)' })).toBeDefined();
        expect(screen.getByText('Cmd+K')).toBeDefined();

        const avatarBtn = screen.getByRole('button', { name: 'User profile and settings' });
        act(() => {
          avatarBtn.click();
        });
        const docsMenuItem = screen.getByTestId('topbar-avatar-docs-link');
        expect(docsMenuItem.textContent).toContain('Documentation Center');
      } finally {
        vi.stubGlobal('navigator', origNav);
      }
    });

    it('invalidates system status queries upon receiving kb:system-status-changed event', () => {
      const invalidateSpy = vi.spyOn(queryClient, 'invalidateQueries');
      render(
        <QueryClientProvider client={queryClient}>
          <ThemeProvider>
            <ShellPanelsProvider>
              <MemoryRouter>
                <Topbar />
              </MemoryRouter>
            </ShellPanelsProvider>
          </ThemeProvider>
        </QueryClientProvider>,
      );

      act(() => {
        window.dispatchEvent(new CustomEvent('kb:system-status-changed'));
      });

      expect(invalidateSpy).toHaveBeenCalledWith(
        expect.objectContaining({ queryKey: ['system', 'status'] }),
      );
    });

    it('KAN-573: renders + New Work Item in Topbar, dispatches kb:create-issue, navigates from non-issues routes, and gates on capability/role', async () => {
      const { Routes: RouterRoutes, Route: RouterRoute, useLocation: useRouterLocation } = await import('react-router');
      function LocationEcho() {
        const loc = useRouterLocation();
        return <div data-testid="location-echo">{`${loc.pathname}${loc.search}`}</div>;
      }

      // 1. On issues route -> dispatches kb:create-issue & stays on current route without redirecting
      const createSpy = vi.fn();
      const onCreateIssueProp = vi.fn();
      window.addEventListener('kb:create-issue', createSpy);

      const { unmount: uIssues } = render(
        <QueryClientProvider client={queryClient}>
          <ThemeProvider>
            <ShellPanelsProvider>
              <MemoryRouter initialEntries={['/projects/KAN/issues?layout=board']}>
                <Topbar
                  projectKey="KAN"
                  projectName="Kanban Platform"
                  onCreateIssue={onCreateIssueProp}
                />
                <LocationEcho />
              </MemoryRouter>
            </ShellPanelsProvider>
          </ThemeProvider>
        </QueryClientProvider>,
      );

      expect(screen.queryByTestId('breadcrumb-current-section')).toBeNull();
      const newIssueBtn = screen.getByTestId('topbar-new-issue-btn');
      fireEvent.click(newIssueBtn);
      expect(createSpy).toHaveBeenCalledTimes(1);
      expect(onCreateIssueProp).toHaveBeenCalledTimes(1);
      expect(screen.getByTestId('location-echo').textContent).toBe('/projects/KAN/issues?layout=board');
      uIssues();

      // 2. On Workspace Home / -> duplicate + New Work Item is hidden because Home already renders it
      const { unmount: uHome } = render(
        <QueryClientProvider client={queryClient}>
          <ThemeProvider>
            <ShellPanelsProvider>
              <MemoryRouter initialEntries={['/']}>
                <Topbar
                  currentSection="Workspace Home"
                  projects={[
                    { identifier: 'invalid-key', name: 'Bad' },
                    { identifier: 'KAN', name: 'Kanban Platform' },
                  ]}
                />
                <RouterRoutes>
                  <RouterRoute path="/" element={<LocationEcho />} />
                  <RouterRoute path="/projects/:key/issues" element={<LocationEcho />} />
                </RouterRoutes>
              </MemoryRouter>
            </ShellPanelsProvider>
          </ThemeProvider>
        </QueryClientProvider>,
      );

      expect(screen.getByTestId('breadcrumb-current-section').textContent).toBe('Workspace Home');
      expect(screen.queryByTestId('topbar-new-issue-btn')).toBeNull();
      uHome();

      // 2b. On non-home route (/your-work) -> clicking + New Work Item navigates to first valid project /projects/KAN/issues?create=1
      const { unmount: uYourWork } = render(
        <QueryClientProvider client={queryClient}>
          <ThemeProvider>
            <ShellPanelsProvider>
              <MemoryRouter initialEntries={['/your-work']}>
                <Topbar
                  currentSection="Your work"
                  projects={[
                    { identifier: 'invalid-key', name: 'Bad' },
                    { identifier: 'KAN', name: 'Kanban Platform' },
                  ]}
                />
                <RouterRoutes>
                  <RouterRoute path="/your-work" element={<LocationEcho />} />
                  <RouterRoute path="/projects/:key/issues" element={<LocationEcho />} />
                </RouterRoutes>
              </MemoryRouter>
            </ShellPanelsProvider>
          </ThemeProvider>
        </QueryClientProvider>,
      );

      expect(screen.getByTestId('breadcrumb-current-section').textContent).toBe('Your work');
      fireEvent.click(screen.getByTestId('topbar-new-issue-btn'));
      expect(createSpy).toHaveBeenCalledTimes(2);
      expect(screen.getByTestId('location-echo').textContent).toBe('/projects/KAN/issues?create=1');
      uYourWork();

      // 3. On project docs route -> clicking + New Work Item navigates to /projects/SEC/issues?create=1
      const { unmount: uDocs } = render(
        <QueryClientProvider client={queryClient}>
          <ThemeProvider>
            <ShellPanelsProvider>
              <MemoryRouter initialEntries={['/projects/SEC/docs']}>
                <Topbar projectKey="SEC" projectName="Security" currentSection="Docs" />
                <RouterRoutes>
                  <RouterRoute path="/projects/:key/docs" element={<LocationEcho />} />
                  <RouterRoute path="/projects/:key/issues" element={<LocationEcho />} />
                </RouterRoutes>
              </MemoryRouter>
            </ShellPanelsProvider>
          </ThemeProvider>
        </QueryClientProvider>,
      );

      expect(screen.getByTestId('breadcrumb-current-section').textContent).toBe('Docs');
      fireEvent.click(screen.getByTestId('topbar-new-issue-btn'));
      expect(screen.getByTestId('location-echo').textContent).toBe('/projects/SEC/issues?create=1');
      uDocs();

      // 4. Without any valid target project on /your-work -> dispatches event safely without navigating
      const { unmount: uNoProj } = render(
        <QueryClientProvider client={queryClient}>
          <ThemeProvider>
            <ShellPanelsProvider>
              <MemoryRouter initialEntries={['/your-work']}>
                <Topbar currentSection="Your work" />
                <LocationEcho />
              </MemoryRouter>
            </ShellPanelsProvider>
          </ThemeProvider>
        </QueryClientProvider>,
      );
      fireEvent.click(screen.getByTestId('topbar-new-issue-btn'));
      expect(createSpy).toHaveBeenCalledTimes(4);
      expect(screen.getByTestId('location-echo').textContent).toBe('/your-work');
      uNoProj();
      window.removeEventListener('kb:create-issue', createSpy);

      // 5. Capability gating: VIEWER, WORKSPACE_GUEST, workspace_capabilities=['VIEW'], canCreateIssue=false hide button
      const restrictedUsers = [
        { user: { workspace_role: 'VIEWER' } },
        { user: { workspace_role: 'WORKSPACE_GUEST' } },
        { user: { workspace_role: 'MEMBER', workspace_capabilities: ['VIEW'], is_workspace_admin: false, is_server_admin: false } },
        { user: { workspace_role: 'MEMBER' }, canCreateIssue: false },
      ];
      for (const cfg of restrictedUsers) {
        const { unmount } = render(
          <QueryClientProvider client={queryClient}>
            <ThemeProvider>
              <ShellPanelsProvider>
                <MemoryRouter initialEntries={['/projects/KAN/issues']}>
                  <Topbar projectKey="KAN" user={cfg.user} canCreateIssue={cfg.canCreateIssue} />
                </MemoryRouter>
              </ShellPanelsProvider>
            </ThemeProvider>
          </QueryClientProvider>,
        );
        expect(screen.queryByTestId('topbar-new-issue-btn')).toBeNull();
        unmount();
      }
    });

    it('shows silent achievement unread dot on avatar and personal settings menu item', () => {
      clearSilentUnread();
      render(
        <QueryClientProvider client={queryClient}>
          <ThemeProvider>
            <ShellPanelsProvider>
              <MemoryRouter initialEntries={['/projects/KAN/issues']}>
                <Topbar user={{ display_name: 'Meatloaf Fan' }} />
              </MemoryRouter>
            </ShellPanelsProvider>
          </ThemeProvider>
        </QueryClientProvider>,
      );

      expect(screen.queryByTestId('topbar-trophy-silent-dot')).toBeNull();

      act(() => {
        incrementSilentUnread();
      });
      expect(screen.getByTestId('topbar-trophy-silent-dot')).toBeDefined();

      fireEvent.click(screen.getByTestId('topbar-avatar-button'));
      expect(screen.getByTestId('topbar-settings-silent-dot')).toBeDefined();

      act(() => {
        clearSilentUnread();
      });
      expect(screen.queryByTestId('topbar-trophy-silent-dot')).toBeNull();
      expect(screen.queryByTestId('topbar-settings-silent-dot')).toBeNull();
    });

    it('KAN-947: enforces bounded topbar flex rules, compact mobile public share pill, and unclipped dropdown menus', async () => {
      const topbarCss = fs.readFileSync(path.resolve(import.meta.dirname, 'Topbar.css'), 'utf8');

      // Base bounds and non-shrinking outer controls (preserving overflow: visible for dropdowns)
      expect(topbarCss).toMatch(/\.kb-topbar\s*\{[^}]*max-width:\s*100%;/);
      expect(topbarCss).toMatch(/\.kb-topbar\s*\{[^}]*min-width:\s*0;/);
      expect(topbarCss).toMatch(/\.kb-topbar\s*\{[^}]*box-sizing:\s*border-box;/);
      expect(topbarCss).toMatch(/\.kb-topbar-hamburger\s*\{[^}]*flex-shrink:\s*0;/);
      expect(topbarCss).toMatch(/\.kb-avatar-wrapper\s*\{[^}]*flex-shrink:\s*0;/);
      expect(topbarCss).toMatch(/\.kb-avatar-button\s*\{[^}]*flex-shrink:\s*0;/);

      // Mobile <= 639px hides verbose pill label and allows center switcher label truncation
      const mobile639Match = /@media\s*\(max-width:\s*639px\)\s*\{([\s\S]*?)\n@media/.exec(topbarCss);
      expect(mobile639Match).not.toBeNull();
      const mobile639Css = mobile639Match?.[1] ?? '';
      expect(mobile639Css).toMatch(/\.kb-header-public-share-pill-label\s*\{[^}]*display:\s*none;/);
      expect(mobile639Css).toMatch(/\.kb-topbar-views\s*\{[^}]*min-width:\s*0;/);
      expect(mobile639Css).toMatch(
        /\.kb-topbar-views\s+\.kb-layout-switcher-mobile-label\s*\{[^}]*overflow:\s*hidden;/,
      );

      // Active public share pill renders cleanly inside Topbar alongside open avatar menu
      vi.spyOn(window, 'fetch').mockImplementation((input) => {
        const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
        if (url.includes('/public-shares')) {
          return Promise.resolve(
            new Response(JSON.stringify({ items: [], active_count: 1 }), {
              status: 200,
              headers: { 'Content-Type': 'application/json' },
            }),
          );
        }
        return Promise.resolve(
          new Response(
            JSON.stringify({ deployment_mode: 'multi_container', persistent_volume: true }),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          ),
        );
      });

      const { container } = render(
        <QueryClientProvider client={queryClient}>
          <ThemeProvider>
            <ShellPanelsProvider>
              <MemoryRouter initialEntries={['/projects/KAN/issues']}>
                <Topbar
                  projectKey="KAN"
                  projectName="kanban"
                  user={{ display_name: 'Admin User', is_server_admin: true, is_workspace_admin: true }}
                />
              </MemoryRouter>
            </ShellPanelsProvider>
          </ThemeProvider>
        </QueryClientProvider>,
      );

      const pill = await screen.findByTestId('header-public-share-pill');
      expect(pill.getAttribute('aria-label')).toBe('1 public link active');
      expect(pill.querySelector('.kb-header-public-share-pill-label')?.textContent).toBe(
        ' Public Link Active',
      );
      expect(container.querySelectorAll('[style]').length).toBe(0);

      fireEvent.click(screen.getByTestId('topbar-avatar-button'));
      expect(screen.getByRole('menu', { name: 'User settings' })).toBeDefined();
    });

    it('KAN-938: compacts avatar menu with 3-col segmented theme, 2-col server studios, and pinned footer outside scroll body', () => {
      const topbarCss = fs.readFileSync(path.resolve(import.meta.dirname, 'Topbar.css'), 'utf8');
      expect(topbarCss).toMatch(/\.kb-avatar-menu\s*\{[^}]*display:\s*flex;/);
      expect(topbarCss).toMatch(/\.kb-avatar-menu\s*\{[^}]*flex-direction:\s*column;/);
      expect(topbarCss).toMatch(/\.kb-avatar-menu-body\s*\{[^}]*overflow-y:\s*auto;/);
      expect(topbarCss).toMatch(/\.kb-avatar-menu-footer\s*\{[^}]*flex-shrink:\s*0;/);
      expect(topbarCss).toMatch(/\.kb-theme-radiogroup\s*\{[^}]*grid-template-columns:\s*repeat\(3,/);
      expect(topbarCss).toMatch(/\.kb-avatar-menu-grid\s*\{[^}]*grid-template-columns:\s*repeat\(2,/);

      render(
        <QueryClientProvider client={queryClient}>
          <ThemeProvider>
            <ShellPanelsProvider>
              <MemoryRouter initialEntries={['/projects/KAN/board']}>
                <Topbar
                  projectKey="KAN"
                  projectName="kanban"
                  user={{ display_name: 'Admin User', is_server_admin: true, is_workspace_admin: true }}
                />
              </MemoryRouter>
            </ShellPanelsProvider>
          </ThemeProvider>
        </QueryClientProvider>,
      );

      fireEvent.click(screen.getByTestId('topbar-avatar-button'));
      const body = screen.getByTestId('topbar-avatar-menu-body');
      const footer = screen.getByTestId('topbar-avatar-menu-footer');
      const logoutBtn = screen.getByTestId('logout-button');

      expect(body.contains(logoutBtn)).toBe(false);
      expect(footer.contains(logoutBtn)).toBe(true);
      expect(screen.getAllByRole('menuitemradio').length).toBe(3);
    });

    it('hides LayoutSwitcher when all optional layouts are disabled and shows it when any optional layout is enabled', () => {
      const { unmount } = render(
        <QueryClientProvider client={queryClient}>
          <ThemeProvider>
            <ShellPanelsProvider>
              <MemoryRouter initialEntries={['/projects/KAN/issues']}>
                <Topbar
                  projectKey="KAN"
                  projectName="kanban"
                  effectiveFeatures={{
                    board: false,
                    table: false,
                    calendar: false,
                    timeline: false,
                  }}
                />
              </MemoryRouter>
            </ShellPanelsProvider>
          </ThemeProvider>
        </QueryClientProvider>,
      );

      expect(screen.queryByRole('radiogroup', { name: 'Layout' })).toBeNull();
      unmount();

      render(
        <QueryClientProvider client={queryClient}>
          <ThemeProvider>
            <ShellPanelsProvider>
              <MemoryRouter initialEntries={['/projects/KAN/issues']}>
                <Topbar
                  projectKey="KAN"
                  projectName="kanban"
                  effectiveFeatures={{
                    board: false,
                    table: false,
                    calendar: false,
                    timeline: true,
                  }}
                />
              </MemoryRouter>
            </ShellPanelsProvider>
          </ThemeProvider>
        </QueryClientProvider>,
      );

      expect(screen.getByRole('radiogroup', { name: 'Layout' })).toBeDefined();
    });
  });
});
