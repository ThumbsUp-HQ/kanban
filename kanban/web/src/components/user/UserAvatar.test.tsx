import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import {
  UserAvatar,
  deriveUserMonogram,
  deriveUserTone,
  isSafeUserAvatarUrl,
} from './UserAvatar';

describe('isSafeUserAvatarUrl', () => {
  it('allows same-origin relative paths and valid blob URLs', () => {
    expect(isSafeUserAvatarUrl('/api/v1/users/u1/avatar?v=abc123')).toBe(true);
    expect(isSafeUserAvatarUrl('/uploads/avatars/a.png')).toBe(true);
    expect(isSafeUserAvatarUrl('blob:https://example.com/1234-5678')).toBe(true);
  });

  it('rejects external, protocol-relative, script, data, padded, and control-char URLs', () => {
    expect(isSafeUserAvatarUrl(null)).toBe(false);
    expect(isSafeUserAvatarUrl(undefined)).toBe(false);
    expect(isSafeUserAvatarUrl('')).toBe(false);
    expect(isSafeUserAvatarUrl('blob:')).toBe(false);
    expect(isSafeUserAvatarUrl(' https://example.com/a.png')).toBe(false);
    expect(isSafeUserAvatarUrl(' /api/v1/users/u1/avatar ')).toBe(false);
    expect(isSafeUserAvatarUrl('/api/v1/users/\u0007avatar')).toBe(false);
    expect(isSafeUserAvatarUrl('/api/v1/users/\u007Favatar')).toBe(false);
    expect(isSafeUserAvatarUrl('http://example.com/a.png')).toBe(false);
    expect(isSafeUserAvatarUrl('https://example.com/a.png')).toBe(false);
    expect(isSafeUserAvatarUrl('javascript:alert(1)')).toBe(false);
    expect(isSafeUserAvatarUrl('vbscript:msgbox(1)')).toBe(false);
    expect(isSafeUserAvatarUrl('data:image/png;base64,AAAA')).toBe(false);
    expect(isSafeUserAvatarUrl('//evil.example/a.png')).toBe(false);
    expect(isSafeUserAvatarUrl('/\\evil.example/a.png')).toBe(false);
  });
});

describe('deriveUserMonogram', () => {
  it('returns ? for redacted principals', () => {
    expect(deriveUserMonogram({ displayName: 'Adam Outler', redacted: true })).toBe('?');
  });

  it('extracts 2 uppercase letters for multi-token names and handles', () => {
    expect(deriveUserMonogram({ displayName: 'Adam Outler' })).toBe('AO');
    expect(deriveUserMonogram({ displayName: 'First Middle Last' })).toBe('FL');
    expect(deriveUserMonogram({ handle: '@adam.outler' })).toBe('AO');
    expect(deriveUserMonogram({ username: '@jane_doe' })).toBe('JD');
    expect(deriveUserMonogram({ email: 'bob.ross@example.com' })).toBe('BR');
  });

  it('handles CamelCase and single-token names', () => {
    expect(deriveUserMonogram({ displayName: 'DayBreak' })).toBe('DB');
    expect(deriveUserMonogram({ displayName: 'admin' })).toBe('A');
    expect(deriveUserMonogram({ email: 'solo@example.com' })).toBe('S');
  });

  it('skips UUID-like strings and falls back to U when empty', () => {
    expect(
      deriveUserMonogram({
        displayName: 'usr_12345678-1234-1234-1234-1234567890ab',
        handle: '@paranoiac.sec',
      }),
    ).toBe('PS');
    expect(
      deriveUserMonogram({
        displayName: '12345678-1234-1234-1234-1234567890ab',
        handle: '',
        username: '',
        email: '',
      }),
    ).toBe('U');
    expect(deriveUserMonogram({ displayName: '!!!' })).toBe('U');
    expect(deriveUserMonogram({ handle: '@', username: '@@', email: '@' })).toBe('U');
    expect(deriveUserMonogram({ email: 'localonly' })).toBe('L');
    expect(deriveUserMonogram({})).toBe('U');
  });
});

describe('deriveUserTone', () => {
  it('returns deterministic 1..6 tone index', () => {
    const t1 = deriveUserTone({ principalId: 'usr-1' });
    const t2 = deriveUserTone({ principalId: 'usr-1' });
    expect(t1).toBe(t2);
    expect(t1).toBeGreaterThanOrEqual(1);
    expect(t1).toBeLessThanOrEqual(6);
    expect(deriveUserTone({})).toBe(1);
  });
});

describe('<UserAvatar />', () => {
  it('renders monogram fallback while loading and swaps to ready on valid image load', () => {
    const onValidImageChange = vi.fn();
    render(
      <UserAvatar
        size="lg"
        avatarUrl="/api/v1/users/u1/avatar?v=123"
        displayName="Adam Outler"
        testId="ua"
        imgTestId="ua-img"
        fallbackTestId="ua-fallback"
        onValidImageChange={onValidImageChange}
      />,
    );

    expect(screen.getByTestId('ua-fallback').textContent).toBe('AO');
    const img = screen.getByTestId<HTMLImageElement>('ua-img');
    expect(img.className).toContain('user-avatar__img--loading');

    Object.defineProperty(img, 'naturalWidth', { value: 64, configurable: true });
    Object.defineProperty(img, 'naturalHeight', { value: 64, configurable: true });
    fireEvent.load(img);

    expect(img.className).toContain('user-avatar__img--ready');
    expect(onValidImageChange).toHaveBeenCalledWith(true);
  });

  it('unmounts broken image on error or 0x0 load and notifies callbacks', () => {
    const onValidImageChange = vi.fn();
    const onImageError = vi.fn();

    const { rerender } = render(
      <UserAvatar
        avatarUrl="/api/v1/users/u1/avatar?v=bad"
        displayName="Bob Ross"
        imgTestId="ua-img"
        fallbackTestId="ua-fallback"
        onValidImageChange={onValidImageChange}
        onImageError={onImageError}
      />,
    );

    const img = screen.getByTestId<HTMLImageElement>('ua-img');
    fireEvent.error(img);

    expect(screen.queryByTestId('ua-img')).toBeNull();
    expect(screen.getByTestId('ua-fallback').textContent).toBe('BR');
    expect(onValidImageChange).toHaveBeenCalledWith(false);
    expect(onImageError).toHaveBeenCalledWith('/api/v1/users/u1/avatar?v=bad');

    // 0x0 natural dimensions also fail closed
    rerender(
      <UserAvatar
        avatarUrl="/api/v1/users/u1/avatar?v=zero"
        displayName="Bob Ross"
        imgTestId="ua-img"
        fallbackTestId="ua-fallback"
        onValidImageChange={onValidImageChange}
        onImageError={onImageError}
      />,
    );
    const zeroImg = screen.getByTestId<HTMLImageElement>('ua-img');
    Object.defineProperty(zeroImg, 'naturalWidth', { value: 0, configurable: true });
    Object.defineProperty(zeroImg, 'naturalHeight', { value: 0, configurable: true });
    fireEvent.load(zeroImg);
    expect(screen.queryByTestId('ua-img')).toBeNull();
    expect(onImageError).toHaveBeenCalledWith('/api/v1/users/u1/avatar?v=zero');
  });

  it('renders redacted state without image and supports non-decorative role', () => {
    const onValidImageChange = vi.fn();
    render(
      <UserAvatar
        avatarUrl="/api/v1/users/u1/avatar"
        displayName="Hidden User"
        redacted
        decorative={false}
        size="2xl"
        testId="ua-redacted"
        imgTestId="ua-img"
        onValidImageChange={onValidImageChange}
      />,
    );

    const root = screen.getByTestId('ua-redacted');
    expect(root.getAttribute('role')).toBe('img');
    expect(root.getAttribute('aria-label')).toBe('Redacted user');
    expect(root.className).toContain('user-avatar--redacted');
    expect(root.className).toContain('user-avatar--2xl');
    expect(root.textContent).toBe('?');
    expect(screen.queryByTestId('ua-img')).toBeNull();
    expect(onValidImageChange).toHaveBeenCalledWith(false);
  });

  it('respects broken prop and derives tone/label from handle, username, or email', () => {
    const { rerender } = render(
      <UserAvatar
        avatarUrl="/api/v1/users/u2/avatar"
        handle="@jane_doe"
        broken
        decorative={false}
        testId="ua-broken"
        imgTestId="ua-img"
      />,
    );
    const brokenRoot = screen.getByTestId('ua-broken');
    expect(brokenRoot.textContent).toBe('JD');
    expect(brokenRoot.getAttribute('aria-label')).toBe('@jane_doe');
    expect(screen.queryByTestId('ua-img')).toBeNull();

    rerender(
      <UserAvatar
        username="@solo_dev"
        decorative={false}
        testId="ua-user"
      />,
    );
    expect(screen.getByTestId('ua-user').textContent).toBe('SD');
    expect(screen.getByTestId('ua-user').getAttribute('aria-label')).toBe('@solo_dev');

    rerender(
      <UserAvatar
        email="alice@example.com"
        decorative={false}
        ariaLabel="Custom Alice"
        testId="ua-email"
      />,
    );
    expect(screen.getByTestId('ua-email').textContent).toBe('A');
    expect(screen.getByTestId('ua-email').getAttribute('aria-label')).toBe('Custom Alice');
  });
});
